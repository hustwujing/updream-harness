import pytest
from sandbox_harness.services.sandbox_gateway.input_estimate import InputCalibration


@pytest.mark.parametrize("field", ["messages", "input"])
async def test_incremental_input_needs_exact_prefix_and_complete_receipt(field):
    cache = InputCalibration()
    scope = ("grant","turn","harness","model","route")
    history = [{"role":"user","content":"private content"}]
    config = {"tools":[{"name":"test"}], "instructions":"private system"}
    first = await cache.begin(scope, {field:history,**config}, 135777, 500000)
    assert not first.matched
    cache.finish(first,65434)
    second = await cache.begin(scope, {**config,field:history+[{"role":"assistant","content":"answer"}]},
                         147945,520000)
    assert second.matched and second.candidate == 81386
    assert "private" not in repr(cache._entries)
    cache.finish(second,None)
    assert not (await cache.begin(scope,{**config,field:history*3},155000,560000)).matched


@pytest.mark.parametrize("change", ["model","turn","route","grant","instructions","tools","rewrite",
                                    "shrink","same","oversize","compact","previous_response","expired"])
async def test_change_drops_calibration(change):
    cache = InputCalibration()
    scope = dict(model="m",turn="t",route="r",grant="g")
    config = dict(instructions="a", tools=[],input=[1,2])
    base = await cache.begin(scope,config,10000,20000)
    cache.finish(base,5000)
    config["input"] = [1,2,3]
    if change in scope:scope[change]="new"
    elif change in {"instructions","tools"}:config[change]="new"
    elif change=="rewrite":config["input"]=[1,3,4]
    elif change=="shrink":config["input"]=[1]
    elif change=="same":config["input"]=[1,2]
    elif change=="previous_response":config["previous_response_id"]="ref"
    elif change=="expired":cache.ttl=0
    ticket=await cache.begin(scope,config,11000,20000000 if change=="oversize" else 25000,
                       generation=change!="compact")
    assert ticket is None or not ticket.matched


async def test_overlapping_calls_cannot_reinstall_stale_calibration():
    cache = InputCalibration(capacity=1)
    first = await cache.begin("s",{"input":[1]},10000,20000)
    later = await cache.begin("s",{"input":[1,2]},11000,21000)
    cache.finish(first,50)
    cache.finish(later,5000)
    cache.finish(later,1)
    assert (await cache.begin("s",{"input":[1,2,3]},12000,22000)).candidate==6762
    await cache.begin("another",{"input":[1]},9000,16000)
    assert len(cache._entries)==1


async def test_saturation_drops_baseline_instead_of_queueing():
    cache = InputCalibration()
    first = await cache.begin("s", {"input":[1]}, 10000, 20000)
    cache.finish(first, 5000)
    async with cache._slots, cache._slots:
        assert await cache.begin("s", {"input":[1,2]}, 12000, 200000) is None
    after = await cache.begin("s", {"input":[1,2,3]}, 13000, 200000)
    assert not after.matched


async def test_trace_metadata_is_bounded_and_does_not_invalidate_unchanged_input():
    cache = InputCalibration()
    first = await cache.begin('scope', {'client_metadata':{'id':'trace-1'},
        'input':[{'role':'user','content':'sample'}]}, 20000, 60000)
    cache.finish(first, 10000)
    second = await cache.begin('scope', {'client_metadata':{'id':'trace-2'},
        'input':[{'content':'sample','role':'user'}, 2]}, 21000, 61000)
    assert second.matched and second.reason == 'append' and second.candidate == 12012
    cache.finish(second, 11000)
    last = await cache.begin('scope', {'client_metadata':{'id':'x'*4096},
        'input':[{'content':'sample','role':'user'}, 2, 3]}, 22000, 62000)
    assert not last.matched and last.reason == 'estimate_changed'


@pytest.mark.parametrize('field', ['messages','input'])
async def test_runtime_prompt_prefix_and_mode_isolation(field, monkeypatch):
    from sandbox_runtime import instructions
    monkeypatch.delenv('SANDBOX_RUNTIME_BUNDLE_ROOT', raising=False)
    monkeypatch.delenv('HARNESS_TASK_MODE', raising=False)
    cache = InputCalibration()
    scope = ('grant','turn','harness','model','route')
    payload = {field:[{'role':'user','content':instructions.input_guidance('claude' if field=='messages' else 'codex')+'demo'}],
               'instructions':instructions.runtime_instructions()}
    cold = await cache.begin(scope,payload,21000,45000)
    assert not cold.matched
    cache.finish(cold,10000)
    payload[field].append({'role':'assistant','content':'ok'})
    warm = await cache.begin(scope,payload,21010,45020)
    assert warm.matched
    cache.finish(warm,10005)
    monkeypatch.setenv('HARNESS_TASK_MODE','1')
    payload['instructions'] = instructions.runtime_instructions()
    payload[field].append({'role':'user','content':'continue'})
    changed = await cache.begin(scope,payload,22000,47000)
    assert not changed.matched


@pytest.mark.parametrize("claude,change,matched", [
    (True, "move", True), (False, "move", False), (True, "rewrite", False),
    (True, "ttl", False), (True, "nested", False)])
async def test_ephemeral_breakpoint_does_not_hide_history_changes(claude, change, matched):
    cache = InputCalibration()
    block = {"type": "text", "text": "unchanged"}
    first = {"role": "user", "content": [{**block, "cache_control": {"type": "ephemeral"}}]}
    ticket = await cache.begin("grant", {"messages": [first]}, 8000, 16000, claude=claude)
    cache.finish(ticket, 5000)
    if change == "rewrite":
        block["text"] = "changed"
    elif change == "ttl":
        block["cache_control"] = {"type": "ephemeral", "ttl": "1h"}
    elif change == "nested":
        block["input"] = {"cache_control": {"type": "ephemeral"}}
    next_ticket = await cache.begin("grant", {"messages": [
        {"role": "user", "content": [block]}, {"role": "assistant", "content": "ok"}]},
        8100, 16200, claude=claude)
    assert next_ticket.matched is matched
    if matched:
        assert next_ticket.candidate == 5250 + 512 + 100 + 64


@pytest.mark.parametrize("route,full,candidate,visual,expected", [
    ("codex/gpt-6", 99118, 49745, 28672, 78417),
    ("codex/gpt-6", 23403, 22771, 0, 23403),
    ("codex/gpt-6.3-astra", 80000, 45000, 0, 45000),
    ("codex/gpt-6.3-astra", 80000, 75000, 8000, 80000),
    ("deepseek/deepseek-v4.1-flash", 160000, 90000, 0, 90000),
])
def test_calibration_guards_and_exact_rollout(route, full, candidate, visual, expected):
    from types import SimpleNamespace
    from sandbox_harness.common.configuration.config import Settings
    from sandbox_harness.common.contracts.domain import Harness
    from sandbox_harness.services.sandbox_gateway.gateway import _calibrated_input
    harness = Harness(route.split("/")[0])
    routes = Settings.model_fields["model_input_calibration_routes"].default_factory() + ["codex/gpt-6"]
    assert route in routes and "deepseek/deepseek-v4.1-flash-local" not in routes
    ticket = SimpleNamespace(matched=True, candidate=candidate)
    meter = dict(context_meter_valid=True, visual_input_estimate=visual)
    assert _calibrated_input(harness, ticket, meter, full) == expected
    meter["context_meter_valid"] = False
    assert _calibrated_input(harness, ticket, meter, full) == full
