import json
import pytest
from types import SimpleNamespace
from sandbox_harness.common.models.model_activity import (OutputProbe, ModelActivity)
from sandbox_harness.common.contracts.domain import (EventKind, Harness, RuntimeEvent, ThreadCreate, TurnCreate, TurnState)
from test_support.legacy_store import (Store)
from sandbox_harness.common.catalog.catalog import (HarnessCatalog)
from sandbox_harness.common.db.core import (CoreRepository)

def test_probe_ignores_headers_and_metadata_until_effective_model_output():
    probe=OutputProbe()
    assert not probe.feed(b'data: {"type":"response.created"}\n\n')
    assert not probe.feed(b'data: {"type":"response.output_text.')
    assert probe.feed(b'delta","delta":"hello"}\n\n')
    assert not probe.feed(b'data: {"type":"response.completed"}\n\n')
    assert probe.completed and not probe.failed
    claude=OutputProbe()
    assert claude.feed(b'data: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"x"}}\n\n')
    assert not claude.feed(b'data: {"type":"error","error":{"type":"overloaded_error"}}\n\n')
    assert claude.failed


def test_probe_counts_public_and_all_generated_text_across_supported_stream_protocols():
    probe=OutputProbe()
    probe.feed('data: {"type":"response.output_text.delta","delta":"你😀"}\n\n'.encode())
    probe.feed(b'data: {"type":"response.reasoning_text.delta","delta":"hidden"}\n\n')
    probe.feed('data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"好"}}\n\n'.encode())
    probe.feed(b'data: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"hidden"}}\n\n')
    probe.feed('data: {"choices":[{"delta":{"content":"é"}},{"delta":{"tool_calls":'
        '[{"function":{"name":"run","arguments":"{\\"x\\":1}"}}]}}]}\n\n'.encode())
    assert probe.output_characters==4
    assert probe.response_characters==26


async def test_model_progress_publishes_primary_to_graph_and_owner_sse_without_content(tmp_path):
    class Events:
        def __init__(self):self.calls=[]
        async def publish_live(self,scope,identity,value):self.calls.append((scope,identity,value))
    store=CoreRepository('sqlite+aiosqlite:///'+str(tmp_path/'progress.db'),namespace='test')
    events=Events();store.events=events
    await store.publish_model_activity_progress(turn_id='a'*32,job_id='',
        model_request_id='request',output_characters=4,response_characters=17)
    assert [(scope,identity) for scope,identity,_ in events.calls]==[
        ('model-turn','a'*32),('turn','a'*32)]
    assert all(value=={'kind':'model_character_progress','turn_id':'a'*32,'job_id':'',
        'model_request_id':'request','output_characters':4,'response_characters':17}
        for _,_,value in events.calls)
    events.calls.clear()
    await store.publish_model_activity_progress(turn_id='a'*32,job_id='b'*32,
        model_request_id='child',output_characters=3,response_characters=9)
    assert [(scope,identity) for scope,identity,_ in events.calls]==[
        ('model-job','b'*32)]

async def test_model_wait_stage_records_actual_model_and_updates_one_item(tmp_path):
    store=Store('sqlite+aiosqlite:///'+str(tmp_path/'models.db'));await store.initialize()
    try:
        profile=HarnessCatalog().resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,title='test'),profile,'owner')
        turn,_,_=await store.create_turn(thread.id,TurnCreate(message='hello',idempotency_key='model-wait-test'),profile,'owner')
        activity=ModelActivity(store,SimpleNamespace(thread_id=thread.id,turn_id=turn.id,model='frozen-model'))
        await activity.start()
        item=(await store.items_after(thread.id))[-1]
        assert item.summary=='等待 frozen-model 响应' and item.status=='in_progress'
        await activity.observe(b'data: {"type":"response.output_text.delta","delta":"hi"}\n\n')
        await activity.flush_progress()
        changed=(await store.items_after(thread.id))[-1]
        assert changed.id==item.id and changed.summary=='frozen-model 正在输出'
        await activity.finish(503)
        final=(await store.items_after(thread.id))[-1]
        assert final.id==item.id and final.status=='failed'
        assert final.payload['http_status']==503 and final.payload['first_output_ms'] is not None
        assert final.payload['response_characters']==final.payload['output_characters']==2
        assert 'hi' not in json.dumps(final.payload)
    finally:await store.close()


async def test_child_job_model_activity_persists_round_with_job_identity():
    class Store:
        def __init__(self):self.persisted=[];self.updated=[];self.live=[]
        async def persist_runtime_event(self,*args,**kwargs):
            self.persisted.append((args,kwargs))
            return SimpleNamespace(item_id='child-model-item')
        async def update_model_activity(self,*args,**kwargs):self.updated.append((args,kwargs))
        async def publish_model_activity_progress(self,**kwargs):self.live.append(kwargs)
    store=Store()
    activity=ModelActivity(store,SimpleNamespace(thread_id='a'*32,turn_id='b'*32,
        job_id='c'*32,sandbox_id='sandbox-1',model='gpt-5.6'))
    await activity.start()
    await activity.observe(b'data: {"type":"response.output_text.delta","delta":"hi"}\n\n')
    await activity.observe(b'data: {"type":"response.completed","response":{"usage":'
        b'{"input_tokens":9,"output_tokens":3}}}\n\n')
    await activity.finish(200)
    if activity.live_character_task:await activity.live_character_task
    assert activity.item_id=='child-model-item' and activity.finished
    assert len(store.persisted)==1 and len(store.updated)==2
    event=store.persisted[0][0][2]
    assert event.kind==EventKind.STEP_STARTED
    assert event.payload['job_id']=='c'*32 and event.payload['phase']=='waiting'
    assert all(call[1]['payload']['job_id']=='c'*32 for call in store.updated)
    assert store.live[-1]['job_id']=='c'*32 and store.live[-1]['output_characters']==2
    assert store.live[-1]['response_characters']==2
    assert activity.first_output_ms is not None
    assert activity.probe.input_tokens==9 and activity.probe.output_tokens==3
    assert store.updated[-1][1]['payload']['output_characters']==2
    assert store.updated[-1][1]['payload']['response_characters']==2


async def test_latest_model_activity_error_returns_only_stable_failed_model_step(tmp_path):
    store=Store('sqlite+aiosqlite:///'+str(tmp_path/'latest-model.db'));await store.initialize()
    try:
        profile=HarnessCatalog().resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,title='test'),profile,'owner')
        turn,_,_=await store.create_turn(thread.id,TurnCreate(message='hello',idempotency_key='latest-model'),profile,'owner')
        activity=ModelActivity(store,SimpleNamespace(thread_id=thread.id,turn_id=turn.id,model='gpt-5.6'))
        await activity.start();await activity.finish(429,'model_token_budget_exhausted')
        assert await store.latest_model_activity_error(turn.id)=='model_token_budget_exhausted'
    finally:await store.close()


@pytest.mark.parametrize('later_state',['pending','success','upstream_failure'])
async def test_later_model_request_fences_older_local_ingress_failure(tmp_path,later_state):
    store=Store('sqlite+aiosqlite:///'+str(tmp_path/'latest-ingress.db'));await store.initialize()
    try:
        profile=HarnessCatalog().resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,title='test'),profile,'owner')
        turn,_,_=await store.create_turn(thread.id,TurnCreate(message='hello',idempotency_key='latest-ingress'),profile,'owner')
        claims=SimpleNamespace(thread_id=thread.id,turn_id=turn.id,model='gpt-5.6')
        local=ModelActivity(store,claims);await local.start();await local.finish(413,'model_request_too_large')
        assert await store.latest_model_activity_error(turn.id)=='model_request_too_large'
        later=ModelActivity(store,claims);await later.start()
        if later_state!='pending':await later.finish(200 if later_state=='success' else 413)
        # A native step may carry similar keys; only Gateway provenance is authoritative.
        await store.persist_runtime_event(thread.id,turn.id,
            RuntimeEvent(kind=EventKind.STEP_STARTED,payload={'name':'native step',
                'model_request_id':'not-a-gateway-request','error_code':'model_request_too_large',
                'is_error':True}), 'native-execution')
        expected = 'model_upstream_too_large' if later_state=='upstream_failure' else ''
        assert await store.latest_model_activity_error(turn.id)==expected
        if later_state=='pending':await later.finish(499,'cancelled')
    finally:await store.close()


def test_malformed_observation_frames_do_not_break_model_stream():
    probe=OutputProbe()
    for frame in [[],{'type':[]},{'type':'content_block_delta','delta':'bad'},{'choices':['bad',{}]}]:
        assert not probe.feed(('data: '+json.dumps(frame)+'\n\n').encode())


def test_usage_logging_distinguishes_missing_and_reported_zero():
    probe=OutputProbe()
    assert probe.input_tokens is None and probe.output_tokens is None
    probe.feed(b'data: {"type":"message_start","message":{"usage":{"input_tokens":42}}}\n\n')
    probe.feed(b'data: {"type":"message_delta","usage":{"output_tokens":0}}\n\n')
    assert probe.input_tokens==42 and probe.output_tokens==0


def test_usage_normalizes_openai_claude_and_deepseek_cache_dimensions():
    rows=[
        b'data: {"type":"response.completed","response":{"usage":{"input_tokens":100,"output_tokens":5,"input_tokens_details":{"cached_tokens":80,"cache_write_tokens":10}}}}\n\n',
        b'data: {"type":"message_start","message":{"usage":{"input_tokens":10,"cache_read_input_tokens":80,"cache_creation_input_tokens":10}}}\n\n'
        b'data: {"type":"message_delta","usage":{"output_tokens":5}}\n\n',
        b'{"usage":{"prompt_tokens":100,"completion_tokens":5,"prompt_cache_hit_tokens":80,"prompt_cache_miss_tokens":20}}',
    ]
    expected=[(10,80,10,5,36),(10,80,10,5,36),(20,80,0,5,33)]
    for raw,value in zip(rows,expected):
        probe=OutputProbe();probe.feed(raw);probe.finish()
        usage=probe.token_usage
        assert (usage.ordinary_input_tokens,usage.cache_read_input_tokens,
            usage.cache_write_input_tokens,usage.output_tokens,
            usage.budget_charge(10,125))==value
        assert probe.input_tokens==100 and probe.output_tokens==5


def test_usage_ignores_malformed_cache_breakdown_without_losing_valid_totals():
    probe=OutputProbe();probe.feed(
        b'data: {"usage":{"input_tokens":42,"output_tokens":3,"input_tokens_details":{"cached_tokens":99}}}\n\n')
    assert probe.input_tokens==42 and probe.output_tokens==3
    assert probe.token_usage.ordinary_input_tokens==42
    assert probe.token_usage.cache_read_input_tokens==0
    probe.feed(b'data: {"usage":{"input_tokens":"secret","output_tokens":-1}}\n\n')
    assert probe.input_tokens==42 and probe.output_tokens==3


@pytest.mark.parametrize("streaming",[True,False])
@pytest.mark.parametrize("reason,expected",[("max_output_tokens","model_output_limit_reached"),
    ("content_filter","model_content_rejected"), ("unknown_marker","model_response_failed")])
async def test_incomplete_model_response_keeps_usage_and_bounded_error(streaming,reason,expected):
    class Sink:
        async def update_model_activity(self,item_id,**kwargs):self.last=kwargs
    sink=Sink()
    activity=ModelActivity(sink,SimpleNamespace(model='model',job_id='job',turn_id='turn'))
    activity.item_id="item"
    response={"status":"incomplete","incomplete_details":{"reason":reason},
        "usage":{"input_tokens":123,"output_tokens":8192}}
    data=(b'data: '+json.dumps({"type":"response.incomplete","response":response}).encode()+b'\n\n'
         if streaming else json.dumps(response).encode())
    activity.probe.feed(data[:20]);activity.probe.feed(data[20:])
    await activity.finish(200)
    assert sink.last['status']=='failed'
    assert sink.last['payload']['error_code']==expected
    assert sink.last['payload']['output_tokens']==8192
    assert reason not in json.dumps(sink.last)


async def test_gateway_cause_isolated_between_primary_and_child_jobs(tmp_path):
    import os
    url=os.getenv("SCOPE_TEST_POSTGRES_URL") or "sqlite+aiosqlite:///"+str(tmp_path/"scope.db")
    store=CoreRepository(url,namespace="scope")
    await store.initialize()
    try:
        profile=HarnessCatalog().resolve("codex","gpt-5.6","standard")
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,title="scope"),profile,"owner")
        turn,_,_=await store.create_turn(thread.id,TurnCreate(message="hello",idempotency_key="scope-primary"),profile,"owner")
        async def finish(job_id,code):
            activity=ModelActivity(store,SimpleNamespace(thread_id=thread.id,turn_id=turn.id,
                model=profile.model,job_id=job_id))
            await activity.start()
            await activity.finish(200,code)
        await finish("","model_output_limit_reached")
        await finish("a"*32,"model_response_failed")
        await finish("b"*32,"")
        assert await store.latest_model_activity_error(turn.id)=="model_output_limit_reached"
        assert await store.latest_model_activity_error(turn.id,job_id="a"*32)=="model_response_failed"
        assert await store.latest_model_activity_error(turn.id,job_id="b"*32)==""
        await finish("a"*32,"")
        assert await store.latest_model_activity_error(turn.id,job_id="a"*32)==""
    finally:
        await store.close()


@pytest.mark.parametrize("status,code,expected",[
    (502,"","model_upstream_unavailable"),(200,"model_response_failed","model_response_failed"),
    (200,"RemoteProtocolError","model_stream_incomplete"),(200,"",""),(502,"model_output_limit_reached","model_output_limit_reached")])
async def test_failed_gateway_receipt_requires_matching_source(tmp_path,status,code,expected):
    from sqlalchemy import update
    from sandbox_harness.common.db.models import ItemRow
    store=Store("sqlite+aiosqlite:///"+str(tmp_path/"gateway.db"))
    await store.initialize()
    try:
        profile=HarnessCatalog().resolve("codex","gpt-5.6","standard")
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,title="scope"),profile,"owner")
        turn,_,_=await store.create_turn(thread.id,TurnCreate(message="hello",idempotency_key="scope-failure"),profile,"owner")
        request=ModelActivity(store,SimpleNamespace(thread_id=thread.id,turn_id=turn.id,model=profile.model,job_id="a"*32))
        await request.start()
        await store.update_model_activity(request.item_id,phase="failed",status="failed",
            payload={"model":profile.model,"http_status":status,"error_code":code,"model_request_id":request.request_id,"job_id":"a"*32})
        assert await store.latest_model_activity_error(turn.id,job_id="a"*32)==expected
        async with store.connections.begin() as db:
            await db.execute(update(ItemRow).where(ItemRow.id==request.item_id).values(
                payload_json=json.dumps({"job_id":"a"*32,"model_request_id":"wrong","http_status":502})))
        assert await store.latest_model_activity_error(turn.id,job_id="a"*32)==""
    finally:
        await store.close()


async def test_stream_progress_writes_are_serial_and_do_not_block_forwarding():
    import asyncio
    entered=asyncio.Event()
    resume=asyncio.Event()
    updates=[]
    class SlowStore:
        async def update_model_activity(self,item,*,phase,status,payload):
            updates.append((phase,payload['output_characters']))
            if phase=='streaming':
                entered.set()
                await resume.wait()
    activity=ModelActivity(SlowStore(),SimpleNamespace(model='test'),progress_persist_seconds=0)
    activity.item_id='item'
    chunk=b'data: {"type":"response.output_text.delta","delta":"x"}\n\n'
    try:
        await asyncio.wait_for(activity.observe(chunk),.3)
        await asyncio.wait_for(entered.wait(),.3)
        for _ in range(20):await asyncio.wait_for(activity.observe(chunk),.3)
        assert updates==[('streaming',1)]
    finally:
        resume.set()
    await activity.finish(200)
    assert updates==[('streaming',1),('streaming',21),('completed',21)]
