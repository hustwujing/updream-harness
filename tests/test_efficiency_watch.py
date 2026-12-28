import json
import pytest

from tools import efficiency_watch as watch
from run_efficiency_release import verify_runtime


class Source:
    calls=[]

    async def fetchrow(self,sql,*args):
        if sql==watch.QUEUE:
            return dict(unexplained=0,same_thread_overlap=4)
        if sql==watch.LIVE:
            return dict(active=1,fast_usage=1,low_budget=0)
        return dict(missing_turn_requests=2,missing_turn_tokens=42,aged_estimates=0)

    async def fetch(self,sql,*args):
        if sql==watch.BUDGET_SQL:
            return [('estimated',2,100,1,60),('missing',1,0,0,0)]
        if sql==watch.FIRST_REQUEST:
            return [dict(model='route',effort='medium',requests=10,p95_ms=3000.5,cache_read_pct=None)]
        if sql==watch.STAGES:
            return [('allocating_sandbox',1,1.111111,1.111111)]
        assert sql==watch.TOOLS_SQL and 'job' in args[1]
        return [dict(op='job',calls=4,succeeded=2,repeated_failures=1,next_same_op_success=1),
                dict(op='native',calls=1,succeeded=1,repeated_failures=0,next_same_op_success=0)]


async def test_watch_separates_budget_and_usage_and_reports_coverage():
    result=await watch.snapshot(Source(),1)
    assert result['alerts']==['missing_turn_requests','receipt_estimated','receipt_missing']
    assert result['first_request'][0]['cache_read_pct'] is None
    assert result['queue']['same_thread_overlap']==4
    assert result['tools'][0]['next_success_pct']==50
    assert result['tools'][0]['repeat_failure_pct']==25
    assert result['tools'][1]['next_success_pct'] is None
    assert result['stages']['allocating_sandbox']['p95_s']==1.111
    assert result['budgets']['estimated']['zero_units']==60
    assert (await watch.snapshot(Source(),0))['alerts']==['fast_usage']
    with pytest.raises(ValueError):
        await watch.snapshot(Source(),32)


def test_matching_telemetry_required_and_duplicate_delivery_ignored(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    path=tmp_path/'.data/logs/fixture.jsonl'
    path.parent.mkdir(parents=True)
    event=dict(signal='log',event_name='runtime.output_check.correction',
        resource={'service.name':'runtime','service.version':'new'},
        attributes={'updream.turn_id':'turn','updream.source_event_id':'original'})
    path.write_text((json.dumps(event)+'\n')*2)
    verify_runtime(0,'new','turn')
    with pytest.raises(AssertionError):
        verify_runtime(0,'old','turn')
    with pytest.raises(AssertionError):
        verify_runtime(0,'new','different')


async def verify_active_child(conn):
    # Shadow only table names within this read-only query. No database writes.
    fixture="""WITH turns AS (
        SELECT 't' id,'COMPLETED' state,now() created_at,'cap' capability_nonce,false cancel_requested
    ), capability_ledger AS (
        SELECT 'cap' nonce,81 token_consumed,100 token_budget
    ), jobs AS (
        SELECT 't' origin_turn_id,'j' id,1 generation,'harness' kind,$1::timestamptz terminal_at
    ), job_attempts AS (
        SELECT 'j' job_id,1 generation,'INFRASTRUCTURE_WAIT' outcome,
            NULL::timestamptz accepted_at,now()-interval '10 minutes' started_at
    ), usage_ledger AS (
        SELECT 't' turn_id,260000 amount,'model_tokens' kind,'gateway' source,now() created_at
    ), events AS (
        SELECT 't' turn_id,'tool_finished' kind,now() created_at,
            '{"tool_recent_failures":2,"is_error":true}'::jsonb payload_json
    ), """
    sql=fixture+watch.LIVE.strip().removeprefix('WITH ')
    row=await conn.fetchrow(sql,None)
    assert row['active']==row['fast_usage']==row['low_budget']==row['prolonged_wait']==1
    assert row['high_usage_no_visible_progress']==row['repeated_failures']==1
    assert not any((await conn.fetchrow(sql,await conn.fetchval('select now()'))).values())


async def test_child_after_parent_completion_postgres():
    import os
    import asyncpg
    url=os.getenv('PARALLEL_TEST_POSTGRES_URL')
    if not url:
        pytest.skip('requires PostgreSQL')
    conn=await asyncpg.connect(url.replace('+asyncpg',''),server_settings={'default_transaction_read_only':'on'})
    try:
        await verify_active_child(conn)
        await verify_first_and_followup(conn)
    finally:
        await conn.close()


async def verify_first_and_followup(conn):
    # A retained Turn outside the report window still makes this a followup.
    fixture="""WITH turns(id,thread_id,created_at,internal,model,reasoning_effort) AS (VALUES
      ('prior','a',now()-interval '3 days',false,'m','medium'),
      ('next','a',now()-interval '3 hours',false,'m','medium'),
      ('new','b',now()-interval '2 hours',false,'m','medium'),
      ('auto','b',now()-interval '1 hour',true,'m','medium')
    ), items AS (
      SELECT id, id turn_id,created_at,'plan' AS type,jsonb_build_object(
        'model_request_id',id,'input_tokens',100,'first_output_ms',n,
        'cache_read_input_tokens',n) AS payload_json
      FROM turns JOIN (VALUES ('next',80),('new',30),('auto',99)) data(id,n) USING(id)
    ), """
    row=await conn.fetchrow(fixture+watch.FIRST_REQUEST.strip().removeprefix('WITH '),1)
    assert row['requests']==3 and row['first_requests']==row['followup_requests']==1
    assert row['first_p95_ms']==row['first_cache_pct']==30
    assert row['followup_p95_ms']==row['followup_cache_pct']==80
    assert row['first_recent']==0 and row['first_no_recent']==1
    assert row['no_recent_cache_pct']==30 and row['recent_cache_pct'] is None
    near=fixture.replace("interval '3 hours'", "interval '150 minutes'")
    row=await conn.fetchrow(near+watch.FIRST_REQUEST.strip().removeprefix('WITH '),1)
    assert row['first_recent']==1 and row['first_no_recent']==0
    assert row['recent_cache_pct']==30 and row['no_recent_cache_pct'] is None
