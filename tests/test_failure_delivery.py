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


async def test_turn_event_history_and_graph_share_one_receipt(tmp_path):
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
        await activity.finish(429,"model_token_budget_exhausted")
        code,_ = await reconcile_native_model_error(store,turn.id,"other","private 503")
        assert code == "model_token_budget_exhausted"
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
        assert view.error_phase == node["failed_phase"] == "capacity"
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
