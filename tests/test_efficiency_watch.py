import json
import pytest

from tools import efficiency_watch as watch
from run_efficiency_release import verify_runtime


class Source:
    calls=[]

    async def fetchrow(self,sql,*args):
        if sql==watch.LIVE:
            return dict(active=1,fast_usage=1,low_budget=0)
        return dict(missing_turn_requests=2,missing_turn_tokens=42,aged_estimates=0)

    async def fetch(self,sql,*args):
        if sql==watch.BUDGET_SQL:
            return [('estimated',2,100,1,60),('missing',1,0,0,0)]
        if sql==watch.STAGES:
            return [('allocating_sandbox',1,1.111111,1.111111)]
        assert sql==watch.TOOLS_SQL and 'job' in args[1]
        return [dict(op='job',calls=4,succeeded=2,repeated_failures=1,next_same_op_success=1),
                dict(op='native',calls=1,succeeded=1,repeated_failures=0,next_same_op_success=0)]


async def test_watch_separates_budget_and_usage_and_reports_coverage():
    result=await watch.snapshot(Source(),1)
    assert result['alerts']==['missing_turn_requests','receipt_estimated','receipt_missing']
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
