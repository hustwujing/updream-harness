"""Read-only model usage reconciliation. Rates, if supplied, are per million tokens."""
import argparse
import asyncio
from collections import defaultdict
from decimal import Decimal
import json
import os
from pathlib import Path
import re

import asyncpg


SQL_WITH_ID = """
WITH ledger AS MATERIALIZED (
  SELECT id,turn_id,job_id,amount
  FROM usage_ledger
  WHERE kind='model_tokens' AND source='gateway' AND unit='token'
    AND created_at >= now()-make_interval(days => $1) AND ($2::text IS NULL OR turn_id=$2)
  LIMIT 100001
), receipts AS (
  SELECT i.turn_id, i.id, i.status, i.payload_json p, l.id ledger_id,
    count(*) over (partition by l.id) AS matches
  FROM ledger l JOIN events e ON e.turn_id=l.turn_id
    AND e.source_execution_id='gateway:'||substr(l.id,7)
  JOIN items i ON i.id=e.item_id AND i.turn_id=e.turn_id AND i.type='plan'
    AND l.id='model:'||(i.payload_json->>'model_request_id')
    AND l.job_id=coalesce(i.payload_json->>'job_id','')
)
SELECT l.turn_id,l.job_id<>'',l.amount,r.status,r.p->>'model',
       r.p->>'ordinary_input_tokens',r.p->>'cache_read_input_tokens',
       r.p->>'cache_write_input_tokens',r.p->>'output_tokens',r.p->>'input_tokens',l.id
FROM ledger l LEFT JOIN receipts r ON l.id=r.ledger_id AND r.matches=1
"""
SQL = "SELECT turn_id,delegated,amount,status,model,ordinary,reads,writes,output,total FROM ("+SQL_WITH_ID+""") AS usage_rows(turn_id,delegated,amount,status,model,ordinary,reads,writes,output,total,ledger_id)"""
FIELDS = ('ordinary_input','cache_read','cache_write','output')


def summarize(rows, rates=None):
    groups = defaultdict(lambda:dict(requests=0, tokens=0, incomplete=0, failed=0,
        failed_tokens=0, **dict.fromkeys(FIELDS,0)))
    failure_parts = defaultdict(lambda: defaultdict(int))
    turns = defaultdict(int)
    for turn, delegated, amount, status, model, *parts in rows:
        turns[turn] += amount
        if not isinstance(model,str) or not re.fullmatch(r'[a-zA-Z0-9._/-]{1,120}',model):
            model = 'unattributed'
        entry_role='job' if delegated else 'primary'
        entry = groups[model,entry_role]
        entry['requests'] += 1
        entry['tokens'] += amount
        if status=='failed':
            entry['failed'] += 1
            entry['failed_tokens'] += amount
        if any(not isinstance(v,str) or not re.fullmatch(r'[0-9]{1,19}',v) for v in parts):
            entry['incomplete'] += 1
            continue
        ordinary,read,write,output,total = map(int,parts)
        if ordinary+read+write!=total or total+output!=amount:
            entry['incomplete'] += 1
            continue
        for k,v in zip(FIELDS,(ordinary,read,write,output)):
            entry[k] += v
            if status=='failed':
                failure_parts[model,entry_role][k]+=v
    report=[]
    for (model, role),entry in sorted(groups.items()):
        values = (rates or {}).get(model)
        estimate = failed_cost = breakdown = None
        if values is not None and model!='unattributed' and not entry['incomplete']:
            prices = [Decimal(str(values[k])) for k in FIELDS]
            if not all(v.is_finite() and v>=0 for v in prices):
                raise ValueError('invalid_rate')
            amounts={k:entry[k]*v/1_000_000 for k,v in zip(FIELDS,prices)}
            breakdown={k:str(v) for k,v in amounts.items()}
            estimate=str(sum(amounts.values()))
            failed_cost=str(sum(failure_parts[model,role][k]*v for k,v in zip(FIELDS,prices))/1_000_000)
        report.append(dict(model=model,role=role,estimated_cost=estimate,cost_by_type=breakdown,failed_cost=failed_cost,**entry))
    ordered=sorted(turns.values())
    input_total = sum(group[k] for group in report for k in FIELDS[:3])
    priced=bool(report) and all(row['estimated_cost'] is not None for row in report)
    return {'estimated_cost':str(sum(Decimal(row['estimated_cost']) for row in report)) if priced else None,
        'unpriced_requests':sum(row['requests'] for row in report if row['estimated_cost'] is None),
        'turns':len(ordered),'tokens':sum(ordered),
        'requests':sum(r['requests'] for r in report),
        'incomplete_requests':sum(r['incomplete'] for r in report),
        'failed_tokens':sum(r['failed_tokens'] for r in report),
        'unattributed_tokens':sum(r['tokens'] for r in report if r['model']=='unattributed'),
        'complete_input_cache_read_ratio':round(sum(r['cache_read'] for r in report)/input_total,6)
            if input_total else None,
        'p95_turn_tokens':ordered[(95*len(ordered)-1)//100] if ordered else 0,'groups':report}


def recover_from_logs(rows,paths):
    """Supplement missing classifications only on an exact request, Turn and token match."""
    pending={r[-1]:r for r in rows if r[4] is None and r[2]>0 and r[-1].startswith('model:')}
    found={}
    if pending:
        for path in paths:
            if path.is_symlink() or not path.is_file():
                continue
            with path.open('rb') as stream:
                for line in stream:
                    if b'model.request.finished' not in line:
                        continue
                    try:
                        event=json.loads(line)
                        if event.get('signal')!='log' or event.get('event_name')!='model.request.finished':
                            continue
                        attrs=event['attributes']
                        key='model:'+attrs['updream.model_request_id']
                        if key not in pending or attrs.get('updream.turn_id')!=pending[key][0]:
                            continue
                        fields=[attrs['updream.'+name] for name in (
                            'ordinary_input_tokens','cache_read_input_tokens','cache_write_input_tokens',
                            'output_tokens','input_tokens')]
                        model=attrs['updream.model']
                        if not isinstance(model,str) or not re.fullmatch(r'[a-zA-Z0-9._/-]{1,120}',model):
                            continue
                        if (not all(type(x) is int and 0<=x<10**19 for x in fields)
                            or sum(fields[:3])!=fields[-1] or sum(fields[:4])!=pending[key][2]):
                            continue
                        outcome=attrs.get('updream.outcome')
                        if outcome not in ('success','failed','completed'):
                            continue
                        data=('failed' if outcome=='failed' else 'completed',model,*map(str,fields))
                        found[key]=data if found.get(key,data)==data else None
                    except (ValueError,TypeError,AttributeError,KeyError):
                        continue
    restored=[(*r[:3],*found[r[-1]]) if found.get(r[-1]) else tuple(r[:-1]) for r in rows]
    return restored,sum(bool(x) for x in found.values())


async def run(args):
    url = os.environ.get('SANDBOX_HARNESS_CORE_DATABASE_URL')
    if args.env_file:
        from dotenv import dotenv_values
        url = dotenv_values(args.env_file,interpolate=False)['SANDBOX_HARNESS_CORE_DATABASE_URL']
    if not url or not 1<=args.days<=31 or (args.turn and not re.fullmatch('[a-f0-9]{32}',args.turn)):
        raise ValueError('invalid_audit_scope')
    conn=await asyncpg.connect(url.replace('postgresql+asyncpg://','postgresql://',1),
        timeout=5,server_settings={'default_transaction_read_only':'on','statement_timeout':'10000'})
    try:
        async with conn.transaction(readonly=True):
            rows=await conn.fetch(SQL_WITH_ID,args.days,args.turn)
            if len(rows)>100000:
                raise OverflowError("narrow_usage_window")
    finally:
        await conn.close()
    rates=json.loads(args.rates.read_text()) if args.rates else None
    rows,n=recover_from_logs(rows,args.logs.glob('gateway-*.jsonl') if args.logs else ())
    print(json.dumps(dict(days=args.days,telemetry_matched=n,**summarize(rows,rates)),indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--days',type=int,default=7)
    parser.add_argument('--turn')
    parser.add_argument('--rates',type=Path)
    parser.add_argument('--logs',type=Path,help='Optionally reconcile missing rows with local Gateway receipts')
    parser.add_argument('--env-file',type=Path)
    try:
        asyncio.run(run(parser.parse_args()))
    except OverflowError:
        raise SystemExit('usage_window_too_large: narrow --days or supply --turn') from None
    except Exception as exc:
        raise SystemExit('usage_report_unavailable '+type(exc).__name__) from None
