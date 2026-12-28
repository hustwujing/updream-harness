"""Read-only operations checks. Emit aggregate metrics only."""
import argparse
import asyncio
import json
import math
from datetime import datetime,timezone,timedelta
from pathlib import Path

import asyncpg
from dotenv import dotenv_values

from sandbox_harness.common.contracts.tool_registry import TOOLS
if __package__:
    from .agent_efficiency_report import BUDGET_SQL
    from .model_usage_report import SQL_WITH_ID, recover_from_logs, summarize
else:
    from agent_efficiency_report import BUDGET_SQL
    from model_usage_report import SQL_WITH_ID, recover_from_logs, summarize


LIVE = """
WITH active AS MATERIALIZED (
 SELECT t.id,t.state,t.created_at,c.token_consumed,c.token_budget
 FROM turns t LEFT JOIN capability_ledger c ON c.nonce=t.capability_nonce
 WHERE (t.state IN ('RUNNING','RESTORING','STARTING') AND NOT t.cancel_requested)
    OR t.id IN (SELECT origin_turn_id FROM jobs WHERE terminal_at IS NULL AND kind='harness')
), signals AS (
 SELECT a.*,
   (SELECT sum(amount) FROM usage_ledger l WHERE l.turn_id=a.id AND l.kind='model_tokens'
      AND l.source='gateway' AND l.created_at>=now()-interval '1 minute') AS recent,
   EXISTS(SELECT 1 FROM events e WHERE e.turn_id=a.id AND e.kind='tool_finished'
      AND e.created_at>=now()-interval '1 minute'
      AND e.payload_json->>'tool_recent_failures' IN ('2','3','4','5','6','7','8','9','10','11','12','13')) AS repeated,
   EXISTS(SELECT 1 FROM events e WHERE e.turn_id=a.id AND e.kind='tool_finished'
       AND e.created_at>=now()-interval '1 minute'
       AND (e.payload_json->>'tool_unchanged_repeats' ~ '^([2-9]|[1-9][0-9]+)$'
         OR e.payload_json->>'tool_consecutive_errors' ~ '^([3-9]|[1-9][0-9]+)$')) AS stalled
 FROM active a
)
SELECT count(*) active,
 count(*) FILTER(WHERE token_budget>0 AND token_consumed>=0.8*token_budget) low_budget,
 count(*) FILTER(WHERE recent>=250000) fast_usage,
 count(*) FILTER(WHERE repeated) repeated_failures,
 count(*) FILTER(WHERE stalled) repeated_without_change_or_errors,
 count(*) FILTER(WHERE recent>=100000 AND state NOT IN ('RESTORING','STARTING') AND NOT EXISTS(
   SELECT 1 FROM events e WHERE e.turn_id=signals.id AND e.created_at>=now()-interval '1 minute'
   AND (e.kind IN ('text_delta','artifact_created') OR
        (e.kind='tool_finished' AND e.payload_json->>'is_error'='false')))) high_usage_no_visible_progress,
 count(*) FILTER(WHERE state IN ('RESTORING','STARTING')
     AND created_at<now()-interval '90 seconds') slow_start,
 (SELECT count(*) FROM jobs j JOIN job_attempts a ON j.id=a.job_id AND j.generation=a.generation
     WHERE a.outcome='INFRASTRUCTURE_WAIT' AND a.accepted_at IS NULL AND j.terminal_at IS NULL
     AND a.started_at<now()-interval '5 minutes') prolonged_wait
FROM signals
"""

COVERAGE = """
SELECT count(*) FILTER(WHERE t.id IS NULL) missing_turn_requests,
 coalesce(sum(l.amount) FILTER(WHERE t.id IS NULL),0) missing_turn_tokens,
 count(*) FILTER(WHERE m.state='estimated' AND m.updated_at<now()-interval '15 minutes') aged_estimates
FROM usage_ledger l LEFT JOIN turns t ON t.id=l.turn_id
LEFT JOIN model_token_reservations m ON l.id LIKE 'model:%' AND m.id=substr(l.id,7)
WHERE l.kind='model_tokens' AND l.source='gateway' AND l.unit='token'
 AND l.created_at>=now()-make_interval(days=>$1)
"""

QUEUE = """
WITH slow AS (
 SELECT t.id,t.thread_id,h.owner_id,t.created_at,t.admitted_at
 FROM turns t JOIN threads h ON h.id=t.thread_id
 WHERE t.created_at>=now()-make_interval(days=>$1)
 AND t.admitted_at-t.created_at>=interval '30 seconds'
), overlap_rows AS (
 SELECT s.id,bool_or(t.thread_id=s.thread_id) same_thread
 FROM slow s LEFT JOIN threads h ON h.owner_id=s.owner_id
 LEFT JOIN turns t ON t.thread_id=h.id AND t.id<>s.id AND t.created_at<s.created_at
   AND t.admitted_at<s.admitted_at AND t.updated_at>=s.admitted_at-interval '1 second'
 GROUP BY s.id
)
SELECT count(*) slow_admissions,count(*) FILTER(WHERE same_thread) same_thread_overlap,
 count(*) FILTER(WHERE NOT same_thread) other_thread_same_owner_overlap,
 count(*) FILTER(WHERE same_thread IS NULL) unexplained
FROM overlap_rows
"""

FIRST_REQUEST = """
WITH timeline AS (
 SELECT i.id,i.turn_id,i.created_at,i.payload_json,
    i.created_at-lag(i.created_at) OVER (
       PARTITION BY coalesce(nullif(i.payload_json->>'model',''),t.model)
       ORDER BY i.created_at,i.id) AS gap
 FROM items i JOIN turns t ON t.id=i.turn_id
 WHERE i.created_at>=now()-make_interval(days=>$1)-interval '30 minutes'
 AND i.type='plan' AND i.payload_json?'model_request_id'
), requests AS (
 SELECT t.id,t.thread_id,t.created_at,t.internal,t.model,t.reasoning_effort,i.payload_json p,i.gap,
 row_number() OVER (PARTITION BY t.id ORDER BY i.created_at,i.id) n,
 bool_or(i.payload_json->>'first_output_ms' IS NOT NULL) OVER (PARTITION BY t.id) output_seen
 FROM turns t JOIN timeline i ON i.turn_id=t.id
 WHERE t.created_at>=now()-make_interval(days=>$1)
 AND coalesce(i.payload_json->>'job_id','')=''
), firsts AS (
 SELECT CASE WHEN internal THEN 'internal'
    WHEN EXISTS (SELECT 1 FROM turns prior WHERE prior.thread_id=requests.thread_id
                 AND prior.created_at<requests.created_at) THEN 'followup'
    ELSE 'first' END cohort,
 coalesce(gap<=interval '30 minutes',false) AS recent,
 CASE WHEN model ~ '^[a-zA-Z0-9][a-zA-Z0-9._/-]{0,79}$' THEN model ELSE 'other' END model,
 CASE WHEN reasoning_effort IN ('none','minimal','low','medium','high','xhigh') THEN reasoning_effort ELSE 'other' END effort,
 (p->>'header_ms')::float header,(p->>'first_output_ms')::float first_ms,
 (p->>'input_tokens')::bigint inp,(p->>'cache_read_input_tokens')::bigint hits,
 coalesce(p->>'error_code','')<>'' failed,output_seen
 FROM requests WHERE n=1
)
SELECT model,effort,count(*) requests,count(first_ms) timed,
 count(*) FILTER(WHERE cohort='first') first_requests,
 count(*) FILTER(WHERE cohort='first' AND recent) first_recent,
 count(*) FILTER(WHERE cohort='first' AND NOT recent) first_no_recent,
 percentile_disc(.5) WITHIN GROUP(ORDER BY inp) FILTER(WHERE cohort='first') first_input_p50,
 percentile_disc(.5) WITHIN GROUP(ORDER BY first_ms) FILTER(WHERE cohort='first' AND recent) recent_p50_ms,
 percentile_disc(.5) WITHIN GROUP(ORDER BY first_ms) FILTER(WHERE cohort='first' AND NOT recent) no_recent_p50_ms,
 round(100.0*sum(hits) FILTER(WHERE inp>0 AND cohort='first' AND recent)/
   nullif(sum(inp) FILTER(WHERE hits IS NOT NULL AND inp>0 AND cohort='first' AND recent),0),1)::float recent_cache_pct,
 round(100.0*sum(hits) FILTER(WHERE inp>0 AND cohort='first' AND NOT recent)/
   nullif(sum(inp) FILTER(WHERE hits IS NOT NULL AND inp>0 AND cohort='first' AND NOT recent),0),1)::float no_recent_cache_pct,
 count(*) FILTER(WHERE cohort='followup') followup_requests,
 percentile_disc(.95) WITHIN GROUP(ORDER BY first_ms) FILTER(WHERE cohort='first') first_p95_ms,
 percentile_disc(.95) WITHIN GROUP(ORDER BY first_ms) FILTER(WHERE cohort='followup') followup_p95_ms,
 round(100.0*sum(hits) FILTER(WHERE inp>0 AND cohort='first')/
   nullif(sum(inp) FILTER(WHERE hits IS NOT NULL AND inp>0 AND cohort='first'),0),1)::float first_cache_pct,
 round(100.0*sum(hits) FILTER(WHERE inp>0 AND cohort='followup')/
   nullif(sum(inp) FILTER(WHERE hits IS NOT NULL AND inp>0 AND cohort='followup'),0),1)::float followup_cache_pct,
 percentile_disc(.5) WITHIN GROUP(ORDER BY first_ms) p50_ms,
 percentile_disc(.95) WITHIN GROUP(ORDER BY first_ms) p95_ms,
 percentile_disc(.95) WITHIN GROUP(ORDER BY header) header_p95_ms,
 count(*) FILTER(WHERE failed) failed,
 count(*) FILTER(WHERE failed AND first_ms IS NULL AND output_seen) later_output,
 count(*) FILTER(WHERE inp>0 AND hits=0) zero_cache_reads,
 count(*) FILTER(WHERE inp>0 AND hits IS NOT NULL) cache_samples,
 sum(inp) input_tokens,sum(hits) FILTER(WHERE inp>0) cache_read_tokens,
 round(100.0*sum(hits) FILTER(WHERE inp>0)/nullif(sum(inp) FILTER(WHERE hits IS NOT NULL AND inp>0),0),1)::float cache_read_pct
FROM firsts GROUP BY model,effort ORDER BY requests DESC,model,effort LIMIT 32
"""


STAGES = """
WITH cohort AS MATERIALIZED (
 SELECT id,created_at,admitted_at FROM turns WHERE created_at>=now()-make_interval(days=>$1)
), boundaries AS (
 SELECT e.turn_id,e.created_at,e.payload_json->>'environment_phase' phase,
   lead(e.created_at) OVER(PARTITION BY e.turn_id ORDER BY e.sequence) AS end_at
 FROM events e JOIN cohort c ON c.id=e.turn_id WHERE kind='state'
), milestones AS (
 SELECT turn_id,
  min(e.created_at) FILTER(WHERE kind='state' AND payload_json->>'state'='CHECKPOINTING') saving_at,
  min(e.created_at) FILTER(WHERE kind='state' AND payload_json->>'state'='CLEANING') cleaning_at,
  max(e.created_at) FILTER(WHERE kind='state' AND payload_json->>'state'='COMPLETED') completed_at,
  min(e.created_at) FILTER(WHERE kind='state' AND payload_json->>'state'='RUNNING') running_at,
  min(e.created_at) FILTER(WHERE kind='step_started' AND payload_json?'model_request_id') requested_at,
  min(e.created_at) FILTER(WHERE kind='step_progress' AND payload_json->>'phase'='streaming'
     AND payload_json?'model_request_id') streaming_at,
  min(e.created_at) FILTER(WHERE kind='text_delta') text_at,
  min(e.created_at) FILTER(WHERE kind='tool_started') tool_at
 FROM events e JOIN cohort c ON c.id=e.turn_id
 WHERE kind IN ('state','step_started','step_progress','text_delta','tool_started')
 GROUP BY turn_id
), samples AS (
 SELECT turn_id,phase,sum(end_at-created_at) elapsed FROM boundaries
 WHERE phase IN ('allocating_sandbox','configuring_runtime','restoring_checkpoint',
   'mounting_project_files','materializing_input','materializing_project_files','starting_harness',
   'saving_outputs','saving_checkpoint','verifying_checkpoint')
 GROUP BY turn_id,phase HAVING bool_and(end_at IS NOT NULL)
 UNION ALL SELECT id,'admission',admitted_at-created_at FROM cohort
 UNION ALL SELECT turn_id,'first_public_text',text_at-c.created_at FROM milestones JOIN cohort c ON c.id=turn_id
 UNION ALL SELECT turn_id,'admitted_to_running',running_at-c.admitted_at FROM milestones JOIN cohort c ON c.id=turn_id
 UNION ALL SELECT turn_id,'finish_total',completed_at-saving_at FROM milestones
 UNION ALL SELECT turn_id,'workspace_save',cleaning_at-saving_at FROM milestones WHERE completed_at IS NOT NULL
 UNION ALL SELECT turn_id,'cleanup',completed_at-cleaning_at FROM milestones
 UNION ALL SELECT turn_id,'running_to_request',requested_at-running_at FROM milestones
 UNION ALL SELECT turn_id,'request_to_first_stream',streaming_at-requested_at FROM milestones
 UNION ALL SELECT turn_id,'stream_to_text',text_at-streaming_at FROM milestones
 UNION ALL SELECT turn_id,'tool_before_text',text_at-tool_at FROM milestones WHERE tool_at<text_at
)
SELECT phase,count(*) samples,
 percentile_disc(.5) WITHIN GROUP (ORDER BY extract(epoch FROM elapsed))::float p50_s,
 percentile_disc(.95) WITHIN GROUP (ORDER BY extract(epoch FROM elapsed))::float p95_s
FROM samples WHERE elapsed>=interval '0 seconds' GROUP BY phase
"""

TOOLS_SQL = """
WITH pairs AS (
 SELECT turn_id,source_execution_id,sequence,kind,created_at,payload_json p,
 lag(created_at) OVER w AS previous_at,lag(kind) OVER w AS previous_kind
 FROM events WHERE kind IN ('tool_started','tool_finished') AND created_at>=now()-make_interval(days=>$1)
 WINDOW w AS (PARTITION BY turn_id,source_execution_id,payload_json->>'tool_use_id' ORDER BY sequence)
), calls AS (
 SELECT turn_id,source_execution_id,sequence,
 CASE WHEN p->>'tool_operation'=ANY($2::text[]) THEN p->>'tool_operation' ELSE 'native' END op,
 (p->>'is_error')::boolean failed,
 p->>'tool_repeated'='true' same_command,
 p->>'tool_unchanged_repeats' ~ '^[1-9][0-9]*$' unchanged,
 CASE WHEN p->>'tool_duration_ms' ~ '^[0-9]{1,12}([.][0-9]{1,6})?$'
      THEN (p->>'tool_duration_ms')::float
      WHEN previous_kind='tool_started' AND p->>'tool_use_id'<>'' AND created_at>=previous_at
      THEN 1000*extract(epoch FROM created_at-previous_at) END ms,
 p ? 'tool_duration_ms' AS native_timing,
 octet_length(p->>'result') result_bytes,
 (p->>'tool_recent_failures') IN ('2','3','4','5','6','7','8','9','10','11','12','13') repeated
 FROM pairs WHERE kind='tool_finished' AND p->>'is_error' IN ('true','false')
), ordered AS (
 SELECT *,lead(failed) OVER(PARTITION BY turn_id,source_execution_id,op ORDER BY sequence) next_failed
 FROM calls
)
SELECT op,count(*) calls,count(*) FILTER(WHERE same_command) repeated_commands,
 count(*) FILTER(WHERE unchanged) unchanged_outputs,count(*) FILTER(WHERE NOT failed) succeeded,
 count(*) FILTER(WHERE failed AND repeated) repeated_failures,
 count(*) FILTER(WHERE failed AND source_execution_id<>'' AND NOT next_failed) next_same_op_success,
 count(ms) timed,count(ms) FILTER(WHERE NOT native_timing) event_timed,percentile_disc(.5) WITHIN GROUP (ORDER BY ms) p50_ms,
 percentile_disc(.95) WITHIN GROUP (ORDER BY ms) p95_ms,
 coalesce(sum(ms),0) total_ms,coalesce(sum(result_bytes),0) result_bytes
FROM ordered GROUP BY op ORDER BY total_ms DESC,op
"""


def metrics(row):
    return {k:round(v,3) if isinstance(v,float) else int(v) if v is not None else None
            for k,v in row.items()}


async def snapshot(conn,days):
    if not days:
        values=metrics(await conn.fetchrow(LIVE))
        return dict(live=values,alerts=[k for k,v in values.items() if k!='active' and v])
    if not 1<=days<=31:
        raise ValueError("invalid_days")
    coverage=metrics(await conn.fetchrow(COVERAGE,days))
    budgets={status:dict(requests=n,units=int(units),zero_usage=zero,zero_units=int(charged))
             for status,n,units,zero,charged in await conn.fetch(BUDGET_SQL,days,None)}
    queue=metrics(await conn.fetchrow(QUEUE,days))
    routes=[]
    for row in await conn.fetch(FIRST_REQUEST,days):
        data=dict(row)
        routes.append(dict(model=data.pop('model'),effort=data.pop('effort'),**metrics(data)))
    alerts=[k for k in ('missing_turn_requests','aged_estimates') if coverage[k]]
    if queue['unexplained']:
        alerts.append('unexplained_admission')
    for state,data in budgets.items():
        if state=='missing' or data['zero_usage']:
            alerts.append('receipt_'+state)
    stages={phase:dict(samples=n,p50_s=round(p50,3),p95_s=round(p95,3))
            for phase,n,p50,p95 in await conn.fetch(STAGES,days)}
    tools=[]
    for row in await conn.fetch(TOOLS_SQL,days,sorted(TOOLS)):
        data=dict(row)
        op=data.pop('op')
        failed=data['calls']-data['succeeded']
        tools.append(dict(operation=op,**metrics(data),
            success_pct=round(100*data['succeeded']/data['calls'],2),
            repeat_failure_pct=round(100*data['repeated_failures']/data['calls'],2),
            next_success_pct=round(100*data['next_same_op_success']/failed,2) if failed else None))
    return dict(days=days,queue=queue,first_request=routes,coverage=coverage,budgets=budgets,stages=stages,tools=tools,alerts=alerts)


PATROL = """
WITH recent AS MATERIALIZED (
 SELECT t.id,t.thread_id,t.state,t.error_code,t.created_at,t.updated_at,
        t.created_at>=now()-make_interval(days=>$1) AS current_window,
        left(t.runtime_code_bundle_digest,12) AS revision,t.harness,t.sandbox_id
 FROM turns t WHERE t.created_at>=now()-make_interval(days=>2*$1)
), workload AS (
 SELECT turn_id,sum(amount) tokens FROM usage_ledger
 WHERE kind='model_tokens' AND unit='token' AND source='gateway'
 AND created_at>=now()-make_interval(days=>2*$1) GROUP BY turn_id
), by_turn AS (
 SELECT r.*,w.tokens,extract(epoch FROM r.updated_at-r.created_at)::float seconds,
   (r.sandbox_id<>'' AND r.sandbox_id=lag(r.sandbox_id) OVER
      (PARTITION BY r.thread_id ORDER BY r.created_at,r.id)) repeated_sandbox,
   (SELECT min(e.created_at) FROM events e WHERE e.turn_id=r.id AND e.kind='text_delta') first_text
 FROM recent r LEFT JOIN workload w ON w.turn_id=r.id
)
SELECT current_window,count(*) turns,count(*) FILTER(WHERE state='FAILED') failed,
 count(*) FILTER(WHERE state='FAILED' AND error_code IN ('other','harness_failed','')) unclassified,
 count(*) FILTER(WHERE tokens>=1000000) high_usage,
 count(*) FILTER(WHERE state='COMPLETED' AND seconds>600) slow,
 count(distinct thread_id) FILTER(WHERE state='FAILED') affected_threads,
 count(*) FILTER(WHERE repeated_sandbox) same_sandbox,
 count(*) FILTER(WHERE sandbox_id<>'') allocated,
 count(first_text) first_samples,
 percentile_disc(.95) WITHIN GROUP(ORDER BY extract(epoch FROM first_text-created_at))::float first_p95_s,
 percentile_disc(.95) WITHIN GROUP(ORDER BY seconds) FILTER(WHERE state='COMPLETED') duration_p95_s,
 count(distinct revision) revisions
 FROM by_turn GROUP BY current_window
"""
FAILURE_TREND = """
SELECT created_at>=now()-make_interval(days=>$1) AS current_window,
 CASE WHEN payload_json->>'tool_operation'=ANY($2::text[]) THEN payload_json->>'tool_operation'
      ELSE 'native' END op,count(*) n,
 count(*) FILTER(WHERE payload_json->>'is_error'='true') failed
 FROM events WHERE kind='tool_finished' AND created_at>=now()-make_interval(days=>2*$1)
 GROUP BY 1,2
"""
VERSIONS = """
SELECT CASE WHEN runtime_code_bundle_digest ~ '^[0-9a-f]{64}$'
             THEN left(runtime_code_bundle_digest,12) ELSE 'unknown' END revision,
       count(*) samples,count(*) FILTER(WHERE state='FAILED') failed,
       count(*) FILTER(WHERE state='COMPLETED') completed,
       percentile_disc(.95) WITHIN GROUP(ORDER BY extract(epoch FROM updated_at-created_at))
          FILTER(WHERE state='COMPLETED')::float duration_p95_s
 FROM turns WHERE created_at>=now()-make_interval(days=>2*$1)
 GROUP BY 1 ORDER BY max(created_at) DESC LIMIT 12
"""


def trend_alerts(current,prior,tools):
    alerts=[]
    if current.get('unclassified',0):alerts.append('unclassified_failures')
    if current.get('slow',0):alerts.append('long_completed_turns')
    if current.get('high_usage',0):alerts.append('high_usage_turns')
    if min(current.get('turns',0),prior.get('turns',0))>=20:
        if current['failed']/current['turns']-prior['failed']/prior['turns']>=.05:
            alerts.append('failure_rate_increase')
    if min(current.get('first_samples',0),prior.get('first_samples',0))>=20:
        if current['first_p95_s']>max(prior['first_p95_s']*1.3,prior['first_p95_s']+3):
            alerts.append('first_text_slowdown')
    rates={(window,op):failed/n for window,op,n,failed in tools if n>=20}
    for window,op in sorted(rates):
        if window and (False,op) in rates and rates[True,op]-rates[False,op]>=.1:
            alerts.append('tool_failure_increase_'+op)
    return alerts


async def patrol(conn,days):
    periods={}
    for row in await conn.fetch(PATROL,days):
        data=dict(row)
        period='current' if data.pop('current_window') else 'previous'
        periods[period]=metrics(data)
    tools=await conn.fetch(FAILURE_TREND,days,sorted(TOOLS))
    alerts=trend_alerts(periods.get('current',{}),periods.get('previous',{}),tools)
    releases=[]
    for row in await conn.fetch(VERSIONS,days):
        data=dict(row)
        releases.append(dict(revision=data.pop('revision'),**metrics(data)))
    if len(releases)>=2:
        latest,prior=releases[:2]
        if min(latest['completed'],prior['completed'])>=20 and latest['duration_p95_s']>max(
                1.3*prior['duration_p95_s'],prior['duration_p95_s']+10):
            alerts.append('runtime_revision_duration_increase')
    return dict(periods=periods,versions=releases),alerts


def acquisition_report(paths,since):
    samples={}
    seen=set()
    for path in paths:
        if path.is_symlink() or not path.is_file() or path.stat().st_mtime<since.timestamp():
            continue
        with path.open('rb') as stream:
            for line in stream:
                if b'sandbox.acquisition.completed' not in line:
                    continue
                try:
                    r=json.loads(line)
                    if (r.get('signal')!='log' or r.get('event_name')!='sandbox.acquisition.completed'
                            or datetime.fromisoformat(r['timestamp'])<since):
                        continue
                    attrs=r['attributes']
                    identity=attrs.get('updream.source_event_id') or r.get('event_id')
                    harness=attrs.get('updream.harness')
                    source=attrs.get('updream.operation')
                    duration=attrs.get('updream.duration_ms')
                    if (harness not in ('codex','claude','deepseek') or source not in
                            ('cold','warm','attached','retained') or identity in seen
                            or type(duration) not in (float,int) or not math.isfinite(duration) or duration<0):
                        continue
                    if identity:seen.add(identity)
                    samples.setdefault(harness+'/'+source,[]).append(duration)
                except (ValueError,KeyError,TypeError,AttributeError,OverflowError):
                    continue
    return {key:{'n':len(v),'p95_ms':sorted(v)[math.ceil(len(v)*.95)-1]} for key,v in samples.items()}


def traffic_registry(path):
    import stat
    try:
        info=path.lstat()
    except FileNotFoundError:
        return {}
    if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode&0o022 or info.st_nlink!=1:
        raise PermissionError("unsafe traffic registry")
    registry={}
    with path.open() as source:
        for line in source:
            key,category=line.strip().split("\t")
            if category in {"smoke","acceptance","fault"} and len(key)==64:
                registry[key]=category
    return registry


# Count ledger entries once per Turn/Job from its first failure. This measures
# associated usage, not causal overhead or the cost of a particular command.
RECOVERY_SQL="""
WITH calls AS (
 SELECT turn_id,''::text job_id,created_at ts,payload_json::jsonb p
 FROM events WHERE kind='tool_finished' AND created_at>=now()-make_interval(days=>$1)
 UNION ALL
 SELECT j.origin_turn_id,j.id,a.created_at,a.payload_json::jsonb
 FROM job_activities a JOIN jobs j ON j.id=a.job_id
 WHERE a.kind='tool_finished' AND a.created_at>=now()-make_interval(days=>$1)
), sessions AS (
 SELECT turn_id,job_id,count(*) calls,
 count(*) FILTER(WHERE p->>'is_error'='true') failures,
 min(ts) FILTER(WHERE p->>'is_error'='true') first_error,
 count(*) FILTER(WHERE p->>'tool_outcome_unknown'='true') unresolved,
 count(*) FILTER(WHERE p->>'tool_repeated_write'='true') repeated_writes,
 count(*) FILTER(WHERE p->>'tool_repeated'='true' AND p->>'tool_operation'=ANY($3::text[])) repeated_cli,
 count(*) FILTER(WHERE p->>'tool_repeated'='false' AND p->>'is_error'='false') first_ok,
 count(*) FILTER(WHERE p->>'tool_repeated'='false') first_seen,
 count(*) FILTER(WHERE p->>'tool_recovery_ms' ~ '^[0-9]{1,6}$') restored,
 sum(CASE WHEN p->>'tool_recovery_ms' ~ '^[0-9]{1,6}$' THEN (p->>'tool_recovery_ms')::int END) elapsed
 FROM calls GROUP BY turn_id,job_id
), labeled AS (
 SELECT s.*,coalesce($2::jsonb->>encode(sha256(convert_to(t.thread_id,'UTF8')),'hex'),'unattributed') traffic,
 CASE WHEN job_id<>'' THEN 'child' WHEN t.internal THEN 'continuation'
      WHEN t.internal=false THEN 'primary' ELSE 'unknown' END AS role,
 CASE WHEN first_error IS NOT NULL THEN
 (SELECT sum(amount) FROM usage_ledger l WHERE l.turn_id=s.turn_id AND l.job_id=s.job_id
 AND l.created_at>first_error AND kind='model_tokens' AND source='gateway' AND unit='token') END tokens,
 first_error IS NOT NULL AND EXISTS(SELECT 1 FROM items i WHERE i.turn_id=s.turn_id
 AND i.type='artifact' AND i.created_at>first_error AND i.payload_json::jsonb->>'partial'='false'
 AND coalesce(i.payload_json::jsonb->>'job_id','')=s.job_id
 AND i.payload_json::jsonb->>'artifact_id'<>'') delivered
 FROM sessions s LEFT JOIN turns t ON t.id=s.turn_id
)
SELECT traffic,role,sum(calls)::int calls,sum(failures)::int failures,
 sum(first_seen)::int first_observed,sum(first_ok)::int first_success,
 sum(restored)::int same_command_recoveries,(sum(elapsed)/nullif(sum(restored),0))::float mean_recovery_ms,
 sum(repeated_writes)::int repeated_write_candidates,sum(unresolved)::int unknown_outcomes,sum(repeated_cli)::int repeated_cli_calls,
 count(first_error) failed_scopes,count(*) FILTER(WHERE delivered) delivered_after_failure,
 sum(tokens)::bigint post_failure_tokens FROM labeled GROUP BY traffic,role ORDER BY traffic,role
"""


async def recovery_report(conn,days,registry):
    return [dict(row) for row in await conn.fetch(RECOVERY_SQL,days,json.dumps(registry),sorted(TOOLS))]


async def run(args):
    url=dotenv_values(args.env_file,interpolate=False)['SANDBOX_HARNESS_CORE_DATABASE_URL']
    conn=await asyncpg.connect(url.replace('postgresql+asyncpg://','postgresql://',1),timeout=5,
        server_settings={'default_transaction_read_only':'on','statement_timeout':'8000',
                         'lock_timeout':'1000','application_name':'efficiency_watch'})
    try:
        async with conn.transaction(readonly=True,isolation='repeatable_read'):
            result=await snapshot(conn,args.days)
            if args.days:
                registry=traffic_registry(args.env_file.parent.parent/'tool-traffic.tsv')
                result['tool_recovery']=await recovery_report(conn,args.days,registry)
                result['patrol'],warnings=await patrol(conn,args.days)
                result['alerts'].extend(warnings)
                ledger=await conn.fetch(SQL_WITH_ID,args.days,None)
                if len(ledger)>100000:
                    raise OverflowError("narrow_usage_window")
        if args.days:
            rates=args.rates or args.env_file.parent/'model-rates.json'
            prices=json.loads(rates.read_text()) if rates.is_file() else None
            paths=args.logs.glob('gateway-*.jsonl') if args.logs else ()
            rows,matched=recover_from_logs(ledger,paths)
            if args.logs:
                result["acquisition"]=acquisition_report(args.logs.glob("platform-worker-*.jsonl"),
                    datetime.now(timezone.utc)-timedelta(days=args.days))
            result['usage']=dict(telemetry_matched=matched,**summarize(rows,prices))
            if result['usage']['unattributed_tokens']:
                result['alerts'].append('unattributed_after_reconciliation')
        if args.journal and not args.days and not result['alerts']:
            return
        print(json.dumps(result,allow_nan=False))
    finally:
        await conn.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file',type=Path,required=True)
    parser.add_argument('--days',type=int,default=0)
    parser.add_argument('--rates',type=Path)
    parser.add_argument('--logs',type=Path)
    parser.add_argument('--journal',action='store_true')
    try:
        asyncio.run(run(parser.parse_args()))
    except Exception:
        raise SystemExit("efficiency_watch_failed") from None
