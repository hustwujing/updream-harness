"""Read-only high-usage cohort analysis. No prompts, paths or identifiers in output."""
import argparse
import asyncio
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path

import asyncpg
from dotenv import dotenv_values

if __package__:
    from .model_usage_report import summarize
else:
    from model_usage_report import summarize


COHORT = """
WITH ledger AS MATERIALIZED (
 SELECT id,turn_id,job_id,amount,created_at FROM usage_ledger
 WHERE source='gateway' AND kind='model_tokens' AND unit='token'
 AND created_at >= $1::timestamptz-make_interval(days=>$2) AND created_at<$1
), high AS MATERIALIZED (
 SELECT turn_id,sum(amount) tokens FROM ledger GROUP BY turn_id
 HAVING sum(amount)>=$3 ORDER BY tokens DESC,turn_id LIMIT 501
)
"""
RECEIPTS = COHORT + """
, receipts AS (
 SELECT l.id,i.status,i.payload_json p,i.created_at,count(*) over(partition by l.id) matches
 FROM high h JOIN ledger l USING(turn_id)
 JOIN events e ON e.turn_id=h.turn_id AND e.source_execution_id='gateway:'||substr(l.id,7)
 JOIN items i ON i.id=e.item_id AND i.turn_id=h.turn_id AND i.type='plan'
  AND l.id='model:'||(i.payload_json->>'model_request_id')
  AND l.job_id=coalesce(i.payload_json->>'job_id','')
)
SELECT l.turn_id,l.job_id,l.amount,r.status,r.p->>'model',
 r.p->>'ordinary_input_tokens',r.p->>'cache_read_input_tokens',
 r.p->>'cache_write_input_tokens',r.p->>'output_tokens',r.p->>'input_tokens'
FROM high h JOIN ledger l USING(turn_id)
LEFT JOIN receipts r ON r.id=l.id AND r.matches=1
ORDER BY h.tokens DESC,h.turn_id,coalesce(r.created_at,l.created_at),l.id LIMIT 100001
"""
FACTS = COHORT + """
, ops AS (
 SELECT e.turn_id,e.source_execution_id,e.sequence,e.kind,e.created_at,
  CASE WHEN kind='tool_started' AND e.source_execution_id<>'' AND
   jsonb_typeof(e.payload_json->'detail'->'command')='string'
   AND length(e.payload_json->'detail'->>'command') BETWEEN 1 AND 65536
   AND coalesce(e.payload_json->'detail'->>'truncated','false')='false'
   THEN jsonb_build_array(e.payload_json->'detail'->>'command',e.payload_json->'detail'->>'cwd') END identity,
  CASE WHEN kind='tool_finished' THEN e.payload_json->>'is_error'='true' END failed,
  CASE WHEN kind='tool_finished' THEN octet_length(e.payload_json->>'result') END bytes
 FROM events e JOIN high USING(turn_id) WHERE e.kind IN ('tool_started','tool_finished')
), ordered AS (
 SELECT *,lag(created_at) OVER (PARTITION BY turn_id,source_execution_id,identity ORDER BY sequence) previous
 FROM ops
), tools AS (
 SELECT turn_id,count(*) FILTER(WHERE kind='tool_finished') calls,
 count(identity) comparable,count(*) FILTER(WHERE failed) errors,
 count(*) FILTER(WHERE identity IS NOT NULL AND created_at-previous BETWEEN interval '0s' AND interval '120s') repeats,
 coalesce(sum(bytes),0)::bigint result_bytes FROM ordered GROUP BY turn_id
), bindings AS (
 SELECT j.origin_turn_id,count(a->>'artifact_id')-count(distinct a->>'artifact_id') shared_inputs
 FROM jobs j JOIN high h ON j.origin_turn_id=h.turn_id
 CROSS JOIN LATERAL jsonb_array_elements(j.request_json::jsonb->'input_artifacts') a
 GROUP BY j.origin_turn_id
), jobs_data AS (
 SELECT j.origin_turn_id,count(*) jobs,count(*) FILTER(WHERE state='FAILED') failed_jobs,
 count(*) FILTER(WHERE EXISTS(SELECT 1 FROM jobs peer WHERE peer.origin_turn_id=j.origin_turn_id
   AND peer.id<>j.id AND peer.created_at<j.terminal_at AND j.created_at<peer.terminal_at)) overlap
 FROM jobs j JOIN high h ON h.turn_id=j.origin_turn_id GROUP BY j.origin_turn_id
)
SELECT h.turn_id,t.internal,t.state,t.error_code,calls,comparable,errors,repeats,result_bytes,jobs,failed_jobs,overlap,
 coalesce(shared_inputs,0) shared_inputs,
 (SELECT count(*) FROM artifacts a WHERE a.turn_id=h.turn_id AND a.path LIKE 'input/%') input_snapshots,
 (SELECT count(*) FROM artifacts a WHERE a.turn_id=h.turn_id AND NOT a.partial AND a.path NOT LIKE 'input/%') artifacts,
 (SELECT count(distinct a.id) FROM items i JOIN artifacts a ON i.payload_json->>'artifact_id'=a.id
    WHERE i.turn_id=h.turn_id AND i.type='artifact' AND NOT a.partial AND a.path NOT LIKE 'input/%') visible_outputs,
 (SELECT count(*) FROM artifacts a WHERE a.turn_id=h.turn_id AND NOT a.partial AND a.path NOT LIKE 'input/%'
     AND a.mime ~ '^(video|audio|image)/') media_files
FROM high h LEFT JOIN turns t ON t.id=h.turn_id LEFT JOIN tools x ON x.turn_id=h.turn_id
LEFT JOIN jobs_data j ON j.origin_turn_id=h.turn_id LEFT JOIN bindings b ON b.origin_turn_id=h.turn_id
"""
ERRORS={'RuntimeStreamInterrupted','harness_failed','model_token_budget_exhausted',
        'model_service_overloaded','sandbox_allocation_timeout','model_rate_limited'}


def analyze(rows, facts, rates=None):
    groups=defaultdict(list)
    for row in rows:
        groups[row[0]].append(tuple(row))
    result=[]
    for turn,items in groups.items():
        data=dict(facts[turn])
        data.pop('turn_id')
        code=data.pop('error_code')
        data['error']=code if code in ERRORS else 'other' if code else None
        if data['state'] is None:
            data['artifacts']=data['media_files']=data['shared_inputs']=None
            data['input_snapshots']=data['visible_outputs']=None
        usage=summarize([(key,bool(job),*tail) for key,job,*tail in items],rates)
        prev={}
        increases=[]
        first_child=0
        declines=0
        for i,(_,job,_,_,_,*counts) in enumerate(items,1):
            raw=counts[-1]
            if not raw or not raw.isdecimal() or len(raw)>19:
                prev[job]=None
                continue
            n=int(raw)
            if job and job not in prev:
                first_child+=n
            if prev.get(job) is not None:
                increases.append((n-prev[job],i))
                declines+=int(n<prev[job]*.6 and prev[job]>=10000)
            prev[job]=n
        step=max(increases,default=(0,None))
        result.append(dict(case=len(result)+1,**data,requests=len(items),tokens=usage['tokens'],
            child_tokens=sum(r[2] for r in items if r[1]),child_initial_input=first_child,
            failed_request_tokens=usage['failed_tokens'],incomplete=usage['incomplete_requests'],
            cache_ratio=usage['complete_input_cache_read_ratio'],largest_growth=max(0,step[0]),
            growth_request=step[1] if step[0]>0 else None,large_input_drops=declines,
            models=usage['groups']))
    return result


async def collect(url, days, threshold, until, rates=None):
    if not 1<=days<=31 or threshold<1 or until.tzinfo is None:
        raise ValueError('invalid_scope')
    conn=await asyncpg.connect(url.replace('postgresql+asyncpg://','postgresql://',1),timeout=5,
        server_settings={'default_transaction_read_only':'on','statement_timeout':'10000'})
    try:
        async with conn.transaction(readonly=True,isolation='repeatable_read'):
            rows=await conn.fetch(RECEIPTS,until,days,threshold)
            if len(rows)>100000 or len({r[0] for r in rows})>500:
                raise ValueError('narrow_scope')
            facts=await conn.fetch(FACTS,until,days,threshold)
    finally:
        await conn.close()
    return analyze(rows,{r['turn_id']:r for r in facts},rates)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--days',type=int,default=7)
    parser.add_argument('--threshold',type=int,default=1_000_000)
    parser.add_argument('--until',type=datetime.fromisoformat,default=datetime.now(timezone.utc))
    parser.add_argument('--env-file',type=Path,required=True)
    parser.add_argument('--rates',type=Path)
    args=parser.parse_args()
    try:
        url=dotenv_values(args.env_file,interpolate=False)['SANDBOX_HARNESS_CORE_DATABASE_URL']
        rate_file=args.rates or args.env_file.parent/'model-rates.json'
        prices=json.loads(rate_file.read_text()) if rate_file.is_file() else None
        cases=asyncio.run(collect(url,args.days,args.threshold,args.until,prices))
        print(json.dumps(dict(until=args.until.isoformat(),days=args.days,cases=cases),indent=2))
    except Exception as exc:
        raise SystemExit('usage_audit_failed '+type(exc).__name__) from None
