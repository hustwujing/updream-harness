"""A single failure must remain identifiable without copying the upstream response."""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import update

from sandbox_harness.common.catalog.catalog import HarnessCatalog
from sandbox_harness.common.contracts.domain import EventKind, Harness, ItemType, ThreadCreate, TurnCreate, TurnState
from sandbox_harness.common.contracts.errors import TURN_FAILURES, ERROR_PHASES
from sandbox_harness.common.contracts.public_errors import public_turn_failure, public_job_result
from sandbox_harness.common.db.models import EventRow
from sandbox_harness.common.execution.turn_broker import reconcile_native_model_error
from sandbox_harness.common.models.model_activity import ModelActivity
from sandbox_harness.services.api.execution_graph import ExecutionGraphProjector
from test_execution_graph import graph_store


@pytest.mark.parametrize("status,local,upstream,expected", [
    (429, "model_token_budget_exhausted", "", "model_token_budget_exhausted"),
    (429, "", "", "model_rate_limited"),
    (503, "", "", "model_service_overloaded"),
    (401, "", "", "model_access_denied"),
    (413, "", "", "model_upstream_too_large"),
    (413, "model_request_too_large", "", "model_request_too_large"),
    (400, "", "context_length_exceeded", "model_context_exceeded"),
    (200, "", "content_policy_violation", "model_content_rejected"),
    (200, "ModelUpstreamIdleTimeout", "", "model_response_idle_timeout"),
    (200, "RemoteProtocolError", "", "model_stream_incomplete"),
])
async def test_diagnose_gateway_fact_without_exposing_response(status,local,upstream,expected):
    class Sink:
        async def update_model_activity(self,item_id,**kwargs):
            self.receipt = kwargs["payload"]
    sink = Sink()
    activity = ModelActivity(sink,SimpleNamespace(model="model",turn_id="t"))
    activity.item_id = "item"
    if upstream:
        body = json.dumps({"type":"error","error":{"code":upstream,"message":"private 503 token=secret"}})
        activity.probe.feed(b"data: "+body.encode()+b"\n\n")
    await activity.finish(status,local)
    receipt = sink.receipt
    assert (receipt["error_code"],receipt["http_status"]) == (expected,status)
    assert receipt["model_request_id"] == activity.request_id
    assert receipt["failed_phase"] in ERROR_PHASES
    assert receipt["error_message"] and receipt["error_action"]
    assert "private" not in str(receipt)


@pytest.mark.parametrize("expected",["model_token_budget_exhausted","model_tool_result_invalid"])
async def test_turn_event_history_and_graph_share_one_receipt(tmp_path,expected):
    store = await graph_store(tmp_path,"failure")
    try:
        profile = HarnessCatalog().resolve("codex","gpt-5.6","standard")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level="standard",title="Test"),profile,"owner")
        turn,_,_ = await store.create_turn(thread.id,TurnCreate(message="test",
            idempotency_key="failure-case"),profile,"owner")
        claims = SimpleNamespace(thread_id=thread.id,turn_id=turn.id,model=profile.model)
        activity = ModelActivity(store,claims)
        await activity.start()
        if expected=="model_token_budget_exhausted":
            await activity.finish(429,"model_token_budget_exhausted")
        else:
            await activity.observe(b'{"error":{"type":"invalid_request_error","param":"messages[3].tool_result"}}')
            await activity.finish(400)
        code,_ = await reconcile_native_model_error(store,turn.id,"other","private 503")
        assert code == expected
        raw = {"code":code,"detail":"private 503 https://private.example","token":"secret"}
        await store.append_item(thread.id,turn.id,ItemType.ERROR,status="failed",summary="private",payload=raw)
        event = await store.append_event(turn.id,EventKind.ERROR,raw)
        assert "private" not in str(event.payload)
        async with store.core.connections.begin() as db:
            await db.execute(update(EventRow).where(EventRow.turn_id==turn.id,
                EventRow.sequence==event.sequence).values(payload_json=json.dumps(raw)))
        await store.set_turn_state(turn.id,TurnState.FAILED,error_code=code,error_detail=raw["detail"])
        view = await store.get_turn(turn.id)
        assert view.error_detail == raw["detail"]
        assert "private" not in view.model_dump_json()
        history = (await store.events_after(turn.id,0))[-1]
        item = (await store.items_after(thread.id))[-1]
        graph = await ExecutionGraphProjector(store).snapshot(thread.id,"owner")
        node = next(n for n in graph["nodes"] if n["type"]=="primary_harness")
        assert event.payload == history.payload == item.payload
        assert view.error_message == event.payload["detail"] == node["error_summary"]
        assert view.error_action == event.payload["action"] == node["error_guidance"]
        assert view.troubleshooting_id == event.payload["troubleshooting_id"] == node["troubleshooting_id"]
        assert view.error_phase == node["failed_phase"] == ("capacity" if expected=="model_token_budget_exhausted" else "input_validation")
        assert "private" not in str((item,history,node))
    finally:
        await store.close()


def test_explicit_code_wins_over_untrusted_numbers_and_unknown_submission_prevents_replay():
    for code,(phase,message,action) in TURN_FAILURES.items():
        failure = public_turn_failure(code=code,detail="private 503 token=secret",turn_id="test")
        assert (failure["error_phase"],failure["error_message"],failure["error_action"]) == (phase,message,action)
        assert phase in ERROR_PHASES and "private" not in str(failure)
    result = public_job_result({"error_code":"provider_input_invalid","side_effect_state":"unknown",
        "error_detail":"private","error_guidance":"retry now"},identity="test",origin="job-worker")
    assert "不要重复提交" in result["error_guidance"] and "private" not in str(result)


@pytest.mark.parametrize('mode', ['gateway','transport'])
async def test_broker_keeps_diagnosis_and_publishes_one_terminal_error(tmp_path, mode):
    import asyncio
    from test_broker import Broker, Runtime, Settings, Store, ObjectStore, SandboxPool, FakeSandboxBackend
    from sandbox_harness.common.contracts.domain import RuntimeResult

    settings = Settings(data_root=tmp_path, database_url='sqlite+aiosqlite:///'+str(tmp_path/'broker.db'),
        backend='fake', gateway_signing_key='k'*32, gateway_url='http://127.0.0.1:9',session_keepalive_seconds=0)
    store = Store(settings.database_url)
    await store.initialize()
    pool = SandboxPool(FakeSandboxBackend(), {h:'' for h in Harness}, {h:0 for h in Harness})
    catalog = HarnessCatalog()
    profile = catalog.resolve('codex','gpt-5.6','standard')
    thread = await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
        reasoning_level='standard',title='diagnostic'),profile,'owner')

    class Failed(Runtime):
        async def run(self,sandbox,**kwargs):
            if mode == 'transport':
                raise RuntimeError('private-transport-detail https://private.example/')
            claims = SimpleNamespace(thread_id=thread.id,turn_id=kwargs['input_id'],model=profile.model)
            activity = ModelActivity(store,claims)
            await activity.start()
            await activity.observe(b'data: {"type":"response.incomplete","response":{"incomplete_details":{"reason":"max_output_tokens"}}}\n\n')
            await activity.finish(200)
            yield RuntimeResult(status='failed',error_code='other',error_detail='private-native-detail')

    broker = Broker(settings,store,ObjectStore(tmp_path/'objects'),pool,Failed(),catalog)
    try:
        turn = await broker.submit(thread.id,TurnCreate(message='demo',idempotency_key='diagnosis-case'))
        async with asyncio.timeout(10):
            while turn.id in broker.tasks:
                await asyncio.sleep(.02)
        current = await store.get_turn(turn.id)
        assert current.state == TurnState.FAILED
        if mode == 'gateway':
            assert current.error_code == 'model_output_limit_reached'
            assert json.loads(current.error_detail)['native_code'] == 'other'
            assert '分段继续' in current.error_action
        events = [r for r in await store.events_after(turn.id,0) if r.kind == EventKind.ERROR]
        assert len(events) == 1 and events[0].payload['troubleshooting_id'] == current.troubleshooting_id
        assert 'private-' not in str(events)+current.model_dump_json()
    finally:
        await broker.close()
        await pool.close()
        await store.close()


@pytest.mark.parametrize('wire', [
    b'\n{\n "error": {"code": "context_length_exceeded"}\n}\n',
    b'data: {"type":"error","error":{"code":"context_length_exceeded"}}',
])
def test_split_error_receipt_has_same_semantics_with_or_without_final_lf(wire):
    from sandbox_harness.common.models.model_activity import OutputProbe, model_failure_code
    probe = OutputProbe()
    for byte in wire:
        probe.feed(bytes([byte]))
    probe.finish()
    assert model_failure_code(400, '', probe) == 'model_context_exceeded'


def test_wrapping_preserves_typed_cause_without_exposing_messages():
    from sandbox_harness.common.execution.turn_broker import turn_exception_code
    from sandbox_harness.common.observability.observability import safe_exception
    import httpx
    cause=httpx.ReadTimeout("token=hidden")
    wrapper=RuntimeError("private")
    wrapper.__cause__=cause
    assert turn_exception_code(wrapper)=="runtime_transport_interrupted"
    cause.__cause__=wrapper
    diagnostic=safe_exception(wrapper)
    assert "ReadTimeout" in diagnostic["exception.stacktrace"]
    assert "private" not in str(diagnostic) and "hidden" not in str(diagnostic)
    wrapper.error_code="model_rate_limited"
    assert turn_exception_code(wrapper)=="model_rate_limited"
    assert turn_exception_code(RuntimeError("model_rate_limited"))=="RuntimeError"


@pytest.mark.parametrize('body,expected,path',[
    ({"error":{"type":"invalid_request_error","param":"messages[12].content[0].tool_use_id"}},
        "model_tool_result_invalid","messages.12.content.0.tool_use_id"),
    ({"error":{"code":"invalid_thinking_signature"}},"model_reasoning_invalid",""),
    ({"detail":[{"type":"invalid_value","loc":["body","max_tokens"]}]},
        "model_output_setting_invalid","body.max_tokens"),
    ({"error":{"code":"invalid_image_format","param":"messages.3.content.1.image_url"}},
        "model_image_invalid","messages.3.content.1.image_url"),
    ({"error":{"type":"invalid_request_error","innererror":{"code":"image_too_large"}}},
        "model_image_too_large",""),
    ({"error":{"status":"INVALID_ARGUMENT","details":[{"fieldViolations":[{"field":"tools[1].input_schema"}]}]}},
        "model_tool_schema_invalid","tools.1.input_schema"),
    ({"error":{"code":"unsupported_parameter","param":"temperature"}},
        "model_parameter_unsupported","temperature"),
    ({"error":{"type":"invalid_request_error","message":"context_length_exceeded secret"}},
        "model_input_rejected",""),
    ({"error":{"type":"private","code":"secret","param":"messages.1.private"}},
        "model_upstream_rejected",""),
    ({"error":{"param":"messages[1].content"}},"model_messages_invalid","messages.1.content"),
    ({"error":{"param":"top_p"}},"model_parameter_invalid","top_p"),
    ({"error":{"code":"context_length_exceeded","param":"messages.1"}},
        "model_context_exceeded","messages.1"),
])
def test_structured_input_rejection_has_bounded_evidence(body,expected,path):
    from sandbox_harness.common.models.model_activity import OutputProbe,model_failure_code
    from sandbox_harness.common.contracts.errors import verified_model_cause
    probe=OutputProbe()
    for byte in json.dumps(body).encode():
        probe.feed(bytes([byte]))
    probe.finish(400)
    assert model_failure_code(400,'',probe)==expected
    assert probe.rejection.field==path
    assert not any(s in str(probe.rejection) for s in ('private','secret'))
    assert verified_model_cause('harness_failed',expected)==expected
    if expected!='model_upstream_rejected':
        assert verified_model_cause('model_request_invalid',expected)==expected
    assert verified_model_cause('model_rate_limited',expected)=='model_rate_limited'
    assert public_turn_failure(code=expected,detail='secret',turn_id='t')['error_action']
    job=public_job_result({'error_code':expected},identity='job',origin='job-worker')
    assert job['error_code']==expected and not job['retryable']


@pytest.mark.parametrize("job_id",["","b"*32])
async def test_gateway_input_failure_has_matching_private_and_public_references(monkeypatch,job_id):
    from sandbox_harness.common.models import model_activity
    from sandbox_harness.common.observability.schema import sanitize_fields
    from sandbox_harness.common.contracts.errors import error_reference
    events=[]
    class Sink:
        async def persist_runtime_event(self,*args):return SimpleNamespace(item_id='model')
        async def update_model_activity(self,item,**kwargs):self.receipt=kwargs['payload']
    def capture(name,**fields):
        if name=='model.failure.diagnosed':
            events.append(sanitize_fields(fields,strict=True))
    monkeypatch.setattr(model_activity.obs,'event',capture)
    sink=Sink()
    activity=ModelActivity(sink,SimpleNamespace(thread_id='f'*32,turn_id='a'*32,model='fixture',job_id=job_id))
    await activity.start()
    activity.upstream_request_id='req_'+'a'*32
    await activity.observe(b'data: {"error":{"code":"invalid_tool_result","type":"invalid_request_error",')
    await activity.observe(b'"param":"messages[2].tool_result","message":"secret body"}}\n\n')
    await activity.finish(400)
    assert len(events)==1
    record=events[0]
    assert record['error.type']=='invalid_request_error'
    assert record['updream.source']=='messages.2.tool_result'
    assert record['updream.reason']=='invalid_tool_result'
    assert record['updream.upstream_request_id']==activity.upstream_request_id
    assert record['updream.troubleshooting_id']==error_reference(
        'job-worker' if job_id else 'broker',job_id or 'a'*32,'model_tool_result_invalid')
    assert 'secret' not in str(record)+str(sink.receipt)
    assert 'req_' not in str(sink.receipt) and 'messages.2' not in str(sink.receipt)


def test_no_truncated_input_or_unknown_paths_in_diagnosis():
    from sandbox_harness.common.models.model_activity import OutputProbe, model_failure_code
    from sandbox_harness.common.models.model_errors import field_path,request_reference
    for v in ["data.unknown","messages[100000].text","body.key=secret","/home/test",["body",{}],["body",True]]:
        assert not field_path(v)
    for v in ['secret','Bearer abc','https://example.org',{'x':'token'},'req_'+'a'*400]:
        assert not request_reference(v)
    probe=OutputProbe()
    probe.feed(b'x'*300000)
    probe.feed(b'data: {"error":{"code":"invalid_tool_result"}}\n\n')
    probe.finish(400)
    assert model_failure_code(400,'',probe)=='model_upstream_rejected'


@pytest.mark.parametrize("message,hint",[
    ("prompt is too long: 210000 tokens > 200000 maximum","prompt_limit"),
    ("messages.0.content.2: Invalid `signature` in `thinking` block","thinking_signature"),
    ("messages[3]: unexpected `tool_use_id` found in `tool_result` blocks: opaque123","tool_result_pairing"),
    ("private prompt is too long: 210000 tokens > 200000 maximum",""),
    ("prompt is too long: 210000 tokens > 200000 maximum private",""),
    ("messages.private: Invalid `signature` in `thinking` block",""),
])
def test_template_hint_never_authorizes_classification_or_retains_content(message,hint):
    from sandbox_harness.common.models.model_activity import OutputProbe,model_failure_code
    probe=OutputProbe()
    probe.feed(json.dumps({'error':{'type':'invalid_request_error','message':message}}).encode())
    probe.finish(400)
    assert probe.rejection.hint==hint
    assert model_failure_code(400,'',probe)=='model_input_rejected'
    assert not any(s in str(probe.rejection) for s in ('opaque123','private','210000'))
