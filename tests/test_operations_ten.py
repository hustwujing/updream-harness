from datetime import datetime,timedelta,timezone
from types import SimpleNamespace

import httpx
import pytest
from sandbox_harness.common.catalog.catalog import HarnessCatalog
from sandbox_harness.common.contracts.domain import Harness, ThreadCreate, TurnCreate, TurnState
from sandbox_harness.common.contracts.sandbox_contracts import SandboxEndpoint
from sandbox_harness.common.sandbox.sandbox import Sandbox
from sandbox_harness.common.sandbox.runtime import RuntimeClient
from sandbox_harness.services.api.execution_graph import aggregate_stage_times
from test_support.legacy_store import Store
from tools.storage_preview import inventory
from tools.efficiency_watch import trend_alerts


def test_inventory_does_not_confuse_grace_with_reclaimable_bytes():
    now=datetime.now(timezone.utc)
    rows=[dict(object_ref=str(n),size=100,modified_at=now-timedelta(seconds=n)) for n in [10,60,120]]
    stats=inventory(rows,{'120'},now,60)
    assert all(v=={'bytes':100,'count':1} for v in stats.values())


def test_alerts_require_sample_size():
    current=dict(turns=20,failed=3,first_samples=20,first_p95_s=30)
    previous=dict(turns=20,failed=1,first_samples=20,first_p95_s=10)
    assert not trend_alerts(current,{},[])
    assert set(trend_alerts(current,previous,[(True,'job',20,5),(False,'job',20,0)]))=={
        'failure_rate_increase','first_text_slowdown','tool_failure_increase_job'}


def test_stage_timings_only_count_closed_intervals():
    t=datetime.now(timezone.utc)
    turn=SimpleNamespace(id='a',created_at=t,admitted_at=t+timedelta(seconds=1))
    rows=[('a',t+timedelta(seconds=n),s) for n,s in [
        (1,'{"environment_phase":"allocating_sandbox"}'),(3,'{"state":"RUNNING"}'),
        (5,'{"state":"CHECKPOINTING"}'),(6,'{"environment_phase":"saving_checkpoint"}'),
        (8,'{"environment_phase":"saving_checkpoint"}'),(9,'{"state":"CLEANING"}')]]
    assert aggregate_stage_times([turn],rows)['a']==dict(queue=1000,allocation=2000,
        execution=2000,save_other=1000,checkpoint=3000)


async def test_paging_preserves_order_and_owner_boundary(tmp_path):
    store=Store("sqlite+aiosqlite:///"+str(tmp_path/'pages.db'))
    await store.initialize()
    try:
        profile=HarnessCatalog().resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level='standard',title='Pages'),profile,'owner')
        ids=[]
        for n in range(5):
            turn,_,_=await store.create_turn(thread.id,TurnCreate(message='test',
                idempotency_key=f'page-turn-{n}'),profile,'owner')
            ids.append(turn.id)
            await store.set_turn_state(turn.id,TurnState.COMPLETED)
        values,cursor=await store.turn_window(thread.id,'owner',2)
        assert [t.id for t in values]==ids[-2:] and cursor==ids[-2]
        with pytest.raises(KeyError):
            await store.turn_window(thread.id,'stranger',2,before=cursor)
        values,cursor=await store.turn_window(thread.id,'owner',3,before=cursor)
        assert [t.id for t in values]==ids[:3] and cursor is None
    finally:
        await store.close()


async def test_reconnect_refreshes_route_without_reposting(monkeypatch):
    async def pause(_):pass
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep',pause)
    class Backend:
        async def endpoint(self,sandbox,port,*,force_refresh=False):
            return SandboxEndpoint(url='http://renewed' if force_refresh else 'http://stale')
    calls=[]
    def respond(request):
        calls.append((request.method,request.url.host))
        if len(calls)==1:raise httpx.ReadError('interrupted')
        assert request.url.path=='/v1/executions/test/events'
        return httpx.Response(200,text='{"type":"result","runtime_sequence":1,"result":{"status":"completed"}}\n')
    runtime=RuntimeClient(backend=Backend(),transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='s',harness=Harness.CODEX,image='i',runtime_url='http://stale',metadata={})
    rows=[row async for row in runtime.run(sandbox,message='once',attachments=[],native_thread_id='',
        reasoning_effort='high',execution_id='test')]
    assert rows[-1].status=='completed' and calls==[('POST','stale'),('GET','renewed')]


def test_telemetry_rollup_skips_unknown_or_duplicate_acquisitions(tmp_path):
    import json
    from tools.efficiency_watch import acquisition_report
    now=datetime.now(timezone.utc)
    def row(key,harness):
        return json.dumps({'signal':'log','timestamp':now.isoformat(),'event_name':'sandbox.acquisition.completed',
            'event_id':key,'attributes':{'updream.harness':harness,'updream.operation':'attached',
                                         'updream.duration_ms':15,'extra':'not-exported'}})
    path=tmp_path/'metrics'
    path.write_text('\n'.join([row('a','codex')]*2+[row('b','unknown')]))
    assert acquisition_report([path],now-timedelta(seconds=30))=={'codex/attached':{'n':1,'p95_ms':15}}


def test_turn_window_keeps_active_and_validates_cursor(tmp_path):
    from fastapi.testclient import TestClient
    from test_job_api import create_app,settings
    app=create_app(settings(tmp_path))
    with TestClient(app) as client:
        client.get('/api/session')
        app.state.broker._schedule=lambda turn_id:None
        thread=client.post('/api/threads',json=dict(harness='codex',model='gpt-5.6',
             reasoning_level='standard',title='Window')).json()
        path='/api/threads/'+thread['id']+'/turns'
        ids=[]
        for i in range(4):
            r=client.post(path,json=dict(message='fixture',delivery_mode='queue',
                idempotency_key='window-fixture-'+str(i)))
            assert r.status_code==200
            ids.append(r.json()['id'])
        assert len(client.get(path).json())==4
        latest=client.get(path+'?overview=true&window=2').json()
        assert latest['turns'][-1]['id']==ids[-1] and latest['next_before']==ids[-2]
        assert ids[0] in [t['id'] for t in latest['turns']]
        prior=client.get(path+'?window=2&before_turn='+latest['next_before']).json()
        assert [t['id'] for t in prior['turns']]==ids[:2]
        assert client.get(path+'?window=2&before_turn=invalid').status_code==404
        assert client.get(path+'?window=99999').status_code==422
        assert client.get('/api/turns/'+ids[0]).json()['id']==ids[0]
