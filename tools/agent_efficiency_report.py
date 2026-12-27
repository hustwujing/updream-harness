"""Bounded read-only efficiency report. No user text, raw tool data or IDs in output."""
import argparse
import asyncio
from collections import Counter,defaultdict
from datetime import datetime,timedelta
import json
import math
import os
from pathlib import Path

import asyncpg

if __package__:
    from .model_usage_report import SQL,summarize
else:
    from model_usage_report import SQL,summarize

TURN_SQL="""
SELECT id,internal,state,error_code,created_at,
       EXTRACT(epoch FROM updated_at-created_at)::float
FROM turns WHERE created_at >= now()-make_interval(days=>$1)
  AND ($2::text IS NULL OR id=$2)
LIMIT 100001
"""
JOBS_SQL="""
SELECT j.group_id,j.id,j.state,a.started_at,a.finished_at
FROM jobs j LEFT JOIN job_attempts a ON a.job_id=j.id
WHERE j.created_at>=now()-make_interval(days=>$1)
  AND ($2::text IS NULL OR j.origin_turn_id=$2)
LIMIT 100001
"""
BUDGET_SQL="""
SELECT coalesce(m.state,'missing') status,count(*) requests,
       coalesce(sum(m.charged),0) charged,
       count(*) filter(where l.amount=0 and m.charged>0) no_usage_requests,
       coalesce(sum(m.charged) filter(where l.amount=0),0) no_usage_charged
FROM usage_ledger l LEFT JOIN model_token_reservations m ON m.id=substr(l.id,7) AND l.id LIKE 'model:%'
WHERE l.kind='model_tokens' AND l.source='gateway' AND l.unit='token'
  AND l.created_at>=now()-make_interval(days=>$1) AND ($2::text IS NULL OR l.turn_id=$2)
GROUP BY 1
"""
TASK_SQL="""
SELECT projected_status,count(*) FROM internal_tasks
WHERE created_at>=now()-make_interval(days=>$1) GROUP BY projected_status
"""
METERS=("instruction_estimate","tool_schema_estimate","tool_output_estimate",
        "visual_input_estimate","conversation_estimate")


def category(code):
    # Operational symptom only. No interpretation of the user's objective.
    for prefix,label in (("model_","model"),("sandbox_","sandbox"),("checkpoint_","checkpoint"),
                         ("artifact_","delivery"),("background_","background"),("runtime_","runtime")):
        if code and code.startswith(prefix):return label
    return "other"


def parallelism(rows):
    groups=defaultdict(lambda:defaultdict(list))
    states={}
    for group,job,state,start,end in rows:
        states[job]=state
        intervals=groups[group][job]
        if start and end and start<end:intervals.append((start,end))
    covered=overlap=busy=0.0
    eligible=parallel=partial=0
    for jobs in groups.values():
        if len(jobs)<2:continue
        if any(not times for times in jobs.values()):
            partial+=1
            continue
        events=defaultdict(Counter)
        for job,intervals in jobs.items():
            for start,end in intervals:
                events[start][job]+=1
                events[end][job]-=1
        active=Counter()
        last=None
        concurrent=False
        for instant,changes in sorted(events.items()):
            if last is not None and active:
                seconds=(instant-last).total_seconds()
                covered+=seconds
                busy+=seconds*len(active)
                if len(active)>1:
                    overlap+=seconds
                    concurrent=True
            active+=changes
            last=instant
        eligible+=1
        parallel+=int(concurrent)
    return dict(job_states=dict(Counter(states.values())),multi_job_groups=eligible,
        incomplete_groups=partial,overlapping_groups=parallel,
        mean_active_jobs=round(busy/covered,3) if covered else None,
        overlapping_time_fraction=round(overlap/covered,4) if covered else None)


def outcomes(turns,ledger):
    counts=Counter()
    timings=defaultdict(list)
    child=Counter()
    roles=defaultdict(Counter)
    symptoms=Counter()
    by_turn=Counter()
    failed=set()
    for turn,delegated,amount,status,*_ in ledger:
        by_turn[turn]+=amount
        if delegated:child[turn]+=amount
        if status=="failed":failed.add(turn)
    dates=[]
    for turn,internal,state,code,created,elapsed in turns:
        dates.append(created)
        role="internal" if internal else "primary"
        row=roles[role]
        row[state]+=1
        if state in ("FAILED","COMPLETED") and elapsed is not None and elapsed>=0:
            timings[role].append(elapsed)
        tokens=by_turn.pop(turn,0)
        row["tokens"]+=tokens
        row["child_tokens"]+=child[turn]
        if state=="FAILED":
            symptoms[category(code)]+=1
            row["failed_turn_tokens"]+=tokens
        if turn in failed:
            row["with_failed_model_request"]+=1
            if state=="COMPLETED":row["completed_after_model_failure"]+=1
        if tokens>=1_000_000:
            row["million_token_turns"]+=1
            row["million_token_volume"]+=tokens
            row["million_child_tokens"]+=child[turn]
            if tokens-child[turn]<1_000_000:row["million_only_with_children"]+=1
        counts[state]+=1
    for role,row in roles.items():
        resolved=row["FAILED"]+row["COMPLETED"]
        row["completed_fraction_of_resolved"]=round(row["COMPLETED"]/resolved,4) if resolved else None
        durations=sorted(timings[role])
        if durations:
            for pct in (50,95):
                row[f"p{pct}_resolved_seconds"]=round(durations[math.ceil(len(durations)*pct/100)-1],2)
    return dict(first_created_at=min(dates).isoformat() if dates else None,
        states=dict(counts),by_role=dict(roles),failure_categories=dict(symptoms),
        without_in_scope_turn=dict(count=len(by_turn),tokens=sum(by_turn.values())))


def context_usage(paths,since,turn_id=None):
    totals=Counter()
    seen=set()
    for path in paths:
        if path.is_symlink() or not path.is_file():continue
        if path.stat().st_mtime<since.timestamp():continue
        with path.open("rb") as stream:
            for line in stream:
                if b'model.budget.reserved' not in line:continue
                try:
                    row=json.loads(line)
                    if row.get("event_name")!="model.budget.reserved" or row.get("signal")!="log":continue
                    if datetime.fromisoformat(row["timestamp"])<since:continue
                    attrs=row["attributes"]
                    if turn_id and attrs.get("updream.turn_id")!=turn_id:continue
                    identity=attrs.get("updream.model_request_id")
                    if not identity or identity in seen:continue
                    seen.add(identity)
                    if attrs.get("updream.context_meter_valid") is not True:
                        totals["unmetered"]+=1
                        continue
                    sizes={key:attrs.get("updream."+key) for key in METERS}
                    if not all(type(v) is int and v>=0 for v in sizes.values()):
                        totals["unmetered"]+=1
                        continue
                    totals.update(sizes)
                    totals["measured"]+=1
                    totals["standalone_compactions"]+=int(attrs.get("updream.operation")=="compaction")
                except (ValueError,KeyError,AttributeError,TypeError):
                    totals["malformed"]+=1
    return dict(totals)


async def run(args):
    if args.env_file:
        from dotenv import dotenv_values
        url=dotenv_values(args.env_file,interpolate=False)["SANDBOX_HARNESS_CORE_DATABASE_URL"]
    else:url=os.environ["SANDBOX_HARNESS_CORE_DATABASE_URL"]
    if not 1<=args.days<=31:raise ValueError("invalid_days")
    conn=await asyncpg.connect(url.replace("postgresql+asyncpg://","postgresql://",1),timeout=5,
        server_settings={"default_transaction_read_only":"on","statement_timeout":"10000"})
    try:
        async with conn.transaction(readonly=True,isolation="repeatable_read"):
            now=await conn.fetchval("select now()")
            turns=await conn.fetch(TURN_SQL,args.days,args.turn)
            ledger=await conn.fetch(SQL,args.days,args.turn)
            jobs=await conn.fetch(JOBS_SQL,args.days,args.turn)
            budget=await conn.fetch(BUDGET_SQL,args.days,args.turn)
            tasks=None if args.turn else dict(await conn.fetch(TASK_SQL,args.days))
            if max(map(len,(turns,ledger,jobs)))>100000:raise OverflowError("narrow_scope")
    finally:await conn.close()
    result=dict(days=args.days,as_of=now.isoformat(),turns=outcomes(turns,ledger),
        usage=summarize(ledger,json.loads(args.rates.read_text()) if args.rates else None),
        jobs=parallelism(jobs),standalone_tasks=tasks,
        budget_by_receipt={row[0]:dict(requests=row[1],charged_units=int(row[2]),
            zero_usage_requests=row[3],zero_usage_units=int(row[4])) for row in budget})
    if args.logs:
        result["context_estimates"]=context_usage(args.logs.glob("*.jsonl"),now-timedelta(days=args.days),args.turn)
    print(json.dumps(result,indent=2,sort_keys=True))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file",type=Path)
    parser.add_argument("--days",type=int,default=7)
    parser.add_argument("--turn")
    parser.add_argument("--logs",type=Path)
    parser.add_argument("--rates",type=Path)
    try:asyncio.run(run(parser.parse_args()))
    except Exception as exc:raise SystemExit("efficiency report unavailable: "+type(exc).__name__) from None
