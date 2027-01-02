"""Runtime CLI contract regressions, no live provider or credentials."""
import hashlib
import json
import sys
from contextlib import contextmanager

import httpx
import pytest

from sandbox_runtime import media_cli,site_cli
from sandbox_runtime import adapters


def test_parallel_claude_results_keep_order_identity_and_failure():
    message={"type":"user","message":{"content":[
        {"type":"tool_result","tool_use_id":"first","content":"ok"},
        {"type":"tool_result","tool_use_id":"second","content":"rejected","is_error":True}]}}
    events=adapters.normalize_many("claude",json.dumps(message),{})
    assert [(e["payload"]["tool_use_id"],e["payload"]["is_error"]) for e in events]==[
        ("first",False),("second",True)]


@pytest.mark.parametrize("harness,message",[
    ("codex",{"type":"item.completed","item":{"id":"a","type":"command_execution","exit_code":2}}),
    ("generic",{"type":"tool_result","tool_use_id":"a","is_error":True}),
    ("deepseek",{"type":"deepseek.notification","event":{"payload":{"event":{
        "type":"tool/end","data":{"callId":"a","isError":True}}}}}),
])
def test_failed_native_tool(harness,message):
    event=adapters.normalize(harness,json.dumps(message),{})
    assert event["payload"]["is_error"] and event["payload"]["tool_use_id"]=="a"


@pytest.fixture
def gateway(tmp_path,monkeypatch):
    token=tmp_path/"token"
    token.write_text("fixture")
    monkeypatch.setenv("HARNESS_CAPABILITY_TOKEN_FILE",str(token))
    monkeypatch.setenv("HARNESS_GATEWAY_URL","http://fixture.invalid")
    monkeypatch.setenv("HARNESS_TURN_ID","turn-a")
    return tmp_path


@pytest.mark.parametrize("corrupt",["html","size","digest","ok"])
def test_media_download_never_replaces_valid_file_on_bad_receipt(gateway,monkeypatch,corrupt):
    target=gateway/"target"
    target.write_bytes(b"old")
    body=b"new"
    headers={"Content-Length":"5" if corrupt=="size" else "3",
             "X-Updream-Artifact-Sha256":hashlib.sha256(b"bad" if corrupt=="digest" else body).hexdigest()}
    def response(*a,**kw):
        return httpx.Response(200,content=b"<html>" if corrupt=="html" else body,
                              headers={} if corrupt=="html" else headers)
    @contextmanager
    def stream(*a,**kw):
        yield response()
    monkeypatch.setattr(httpx,"get",response)
    monkeypatch.setattr(httpx,"stream",stream)
    result=media_cli.main(["fetch","--job-id","job","--output",str(target)])
    assert result==(0 if corrupt=="ok" else 1)
    assert target.read_bytes()==(body if corrupt=="ok" else b"old")
    assert not list(gateway.glob("*.partial"))


def test_draft_keys_retry_in_turn_but_not_in_following_turn(gateway,monkeypatch):
    source=gateway/"site"
    source.mkdir()
    (source/"index.html").write_text("ok")
    monkeypatch.setenv("SANDBOX_SITE_OUTPUT_ROOT",str(gateway))
    keys=[]
    def send(url,**kw):
        keys.append(kw["params"]["idempotency_key"])
        return httpx.Response(200,json={"id":"draft","status":"awaiting_confirmation"})
    monkeypatch.setattr(httpx,"post",send)
    media=[]
    for turn in ("a","a","b"):
        monkeypatch.setenv("HARNESS_TURN_ID",turn)
        media.append(media_cli.default_idempotency_key({"kind":"image"}))
        assert site_cli.main(["prepare","--source",str(source),"--name","X","--slug","example"])==0
    for series in (keys,media):
        assert series[0]==series[1] and series[0]!=series[2]


COMMANDS={
    'artifact':'emit --job-id j --generation 1 --path x --role output --item-key i --position 0 --filename x --disposition candidate',
    'background':'list', 'file':'allocate --role temporary --name probe',
    'interaction':'question --prompt ok', 'job':'catalog', 'media':'commit',
    'preview':'status j', 'progress':'--code abc --title ok', 'review':'--request {"artifact_ids":["example"],"rubric":"check","idempotency_key":"test-review"}',
    'site':'status --job-id j', 'task':'fail --reason x', 'user_skill':'list',
}


@pytest.mark.parametrize("tool",COMMANDS)
@pytest.mark.parametrize("fault",["timeout","503","422","bad200"])
def test_cli_failures_never_succeed_or_leak(gateway,monkeypatch,capsys,tool,fault):
    import importlib,io,urllib.error,urllib.request
    module=importlib.import_module("sandbox_runtime."+tool+"_cli")
    monkeypatch.setenv("HARNESS_TASK_MODE","1")
    monkeypatch.setenv("HARNESS_CHILD_MODE","0")
    monkeypatch.setattr(sys,"argv",["probe",*COMMANDS[tool].split()])
    status={"bad200":200,"503":503,"422":422}.get(fault)
    body=b'{"detail":{"code":"request_invalid","private":"do-not-echo"}}' if fault=="422" else b"do-not-echo"
    headers={"x-request-id":"a"*32}
    calls=[]
    def http(*args,**kwargs):
        calls.append(1)
        if fault=="timeout":raise httpx.ReadTimeout("do-not-echo")
        return httpx.Response(status,content=body,headers=headers)
    def local(*args,**kwargs):
        calls.append(1)
        if fault=="timeout":raise TimeoutError("do-not-echo")
        if status!=200:raise urllib.error.HTTPError("http://fixture",status,"do-not-echo",headers,io.BytesIO(body))
        return io.BytesIO(body)
    monkeypatch.setattr(urllib.request,"urlopen",local)
    monkeypatch.setattr(httpx,"get",http)
    monkeypatch.setattr(httpx,"post",http)
    try:rc=module.main()
    except SystemExit as exc:rc=exc.code
    result=capsys.readouterr()
    assert rc in {1,2} and calls==[1]
    assert "do-not-echo" not in result.err+result.out
    error=json.loads(result.err or result.out)
    assert error.get("code") or error.get("error_code")
    if fault in {"503","422"}:assert error["request_id"]=="a"*32
    if fault=="422":assert error["code"]=="request_invalid"
    if tool in {"media","task","review","artifact","interaction"} and fault in {"timeout","503","bad200"}:
        assert error["side_effect_state"]=="unknown" and not error["retryable"]


def test_preview_retains_both_failures(monkeypatch,capsys):
    from sandbox_runtime import preview_cli
    from unittest.mock import Mock
    monkeypatch.setattr(sys,"argv",["preview","start","--name","p","--port","8088","--","fixture"])
    monkeypatch.setattr(preview_cli,"call",Mock(side_effect=[{"id":"preview-1"},TimeoutError()]))
    monkeypatch.setattr(preview_cli,"wait_ready",Mock(side_effect=preview_cli.BackgroundCLIError(
        {"code":"preview_readiness_failed"})))
    with pytest.raises(SystemExit):preview_cli.main()
    error=json.loads(capsys.readouterr().err)
    assert error["job_id"]=="preview-1" and not error["cleanup_confirmed"]
    assert error["allowed_actions"]==["status","stop"]


def test_registered_tool_error_is_display_only():
    from sandbox_harness.common.observability.observability import tool_diagnostic
    failure={"error_code":"tool_timeout","request_id":"d"*32,"side_effect_state":"unknown","secret":"private"}
    assert tool_diagnostic({"result":{"stderr":json.dumps(failure)}})=={
        "error_code":"tool_timeout","tool_request_id":"d"*32,"tool_outcome_unknown":True}
    assert tool_diagnostic({"result":{"stderr":'{"error_code":"private"}'}})=={"error_code":"tool_unknown_failure"}


async def test_tool_finish_matches_execution_and_replay(tmp_path):
    import os
    from sandbox_harness.common.catalog.catalog import HarnessCatalog
    from sandbox_harness.common.contracts.domain import EventKind,Harness,RuntimeEvent,ThreadCreate,TurnCreate
    from sandbox_harness.common.db.core import CoreRepository
    url=os.getenv("SCOPE_TEST_POSTGRES_URL") or "sqlite+aiosqlite:///"+str(tmp_path/"tools.db")
    store=CoreRepository(url,namespace="tool-test")
    await store.initialize()
    try:
        profile=HarnessCatalog().resolve("codex","gpt-5.6","standard")
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,title="tools"),profile,"owner")
        turn,_,_=await store.create_turn(thread.id,TurnCreate(message="start",idempotency_key="tool-test"),profile,"owner")
        async def record(execution,kind,seq):
            value=RuntimeEvent(kind=kind,runtime_sequence=seq,payload={
                "name":"tool","tool_use_id":"same","is_error":kind==EventKind.TOOL_FINISHED})
            return await store.persist_runtime_event(thread.id,turn.id,value,execution)
        one=await record("one",EventKind.TOOL_STARTED,1)
        two=await record("two",EventKind.TOOL_STARTED,1)
        finished=await record("one",EventKind.TOOL_FINISHED,2)
        replay=await record("one",EventKind.TOOL_FINISHED,2)
        assert one.item_id==finished.item_id==replay.item_id!=two.item_id
        assert replay.sequence==finished.sequence
        rows=await store.items_after(thread.id,0,10,"owner")
        assert {r.id:r.status for r in rows if r.id in (one.item_id,two.item_id)}=={
            one.item_id:"failed",two.item_id:"in_progress"}
    finally:await store.close()


def test_tool_report_deduplicates_without_showing_inputs(tmp_path):
    from tools.tool_call_report import report
    def row(identity,status,duration):
        return json.dumps({"signal":"log","event_name":"runtime.tool.finished","event_id":identity,
            "attributes":{"updream.operation":"media","updream.outcome":status,
                          "updream.duration_ms":duration,"updream.error_code":"tool_timeout",
                          "raw":"private"}})
    path=tmp_path/"events.jsonl"
    path.write_text("\n".join([row("first","failed",100),row("first","failed",100),
                                row("second","success",20)]))
    assert report([path])=={"media":{"duration_ms":120,"failed_ms":100,"repeated_failures":0,"repeated_failure_ms":0,"calls":2,"failed":1,"failure_percent":50,
        "interrupted":0,"p50_ms":20,"p95_ms":100,"errors":{"tool_timeout":1}}}


@pytest.mark.parametrize("tool,args",[
    ("file",["deliver","--source","/workspace/tmp/source","--name","output.txt"]),
    ("background",["start","--name","test","--","true"]),
    ("user_skill",["list"]),
])
@pytest.mark.parametrize("body",[b'{"success":false,"error":"rejected"}',b'{"unrelated":true}'])
def test_rejects_business_failure_or_wrong_shape(tool,args,body,monkeypatch,capsys):
    import io,importlib,urllib.request
    module=importlib.import_module("sandbox_runtime."+tool+"_cli")
    monkeypatch.setattr(sys,"argv",["fixture",*args])
    monkeypatch.setattr(urllib.request,"urlopen",lambda *a,**kw:io.BytesIO(body))
    try:code=module.main()
    except SystemExit as exc:code=exc.code
    assert code==1
    assert json.loads(capsys.readouterr().err)["error_code"]=="tool_receipt_invalid"


def test_unregistered_tool_error_preserves_safe_context_only():
    from sandbox_harness.common.observability.observability import tool_diagnostic
    payload={"error_code":"unregistered_fixture","phase":"submission","request_id":"d"*32,
             "side_effect_state":"unknown","retryable":True,"action":"untrusted"}
    result=tool_diagnostic({"result":{"stderr":json.dumps(payload)}})
    assert result=={"error_code":"tool_unknown_failure","tool_request_id":"d"*32,
                    "tool_outcome_unknown":True,"tool_phase":"submission"}


def test_exported_registry_matches_source_and_all_receipts_are_checked():
    from sandbox_harness.common.contracts.tool_registry import COMMANDS,READS,browser_registry
    from sandbox_runtime.tool_io import ToolFailure,receipt
    from pathlib import Path
    path=Path(__file__).resolve().parents[1]/"web/src/tool-contracts.json"
    assert json.loads(path.read_text())==browser_registry()
    assert len(COMMANDS)==12
    assert READS<={f"{tool}.{cmd}" for tool,cmds in COMMANDS.items() for cmd in cmds}
    for tool,cmds in COMMANDS.items():
        for command,fields in cmds.items():
            if fields.startswith("@"):continue
            for raw in ('{"ok":false}', '{"success":false}', '{"unrelated":true}'):
                with pytest.raises(ToolFailure):
                    receipt(raw,operation=(tool,command))


@pytest.mark.parametrize("tool,args",[
    ("file",["deliver","--name","x","--source","relative.txt"]),
    ("background",["start","--name","x","--timeout","nan","--","true"]),
    ("preview",["status","../missing"]),
    ("progress",["--code","bad code","--title","x"]),
    ("task",["continue","--reason","x","--next-step"," "]),
    ("interaction",["approval","--prompt"," "]),
])
def test_preflight_has_no_rpc(tool,args,monkeypatch,capsys):
    import urllib.request,importlib
    monkeypatch.setenv("HARNESS_TASK_MODE","1")
    monkeypatch.setattr(urllib.request,"urlopen",lambda *a,**k:pytest.fail("unexpected request"))
    monkeypatch.setattr(sys,"argv",["fixture",*args])
    try:code=importlib.import_module("sandbox_runtime."+tool+"_cli").main()
    except SystemExit as exc:code=exc.code
    assert code and json.loads(capsys.readouterr().err)["phase"]=="input_validation"


def test_repeated_tool_failure_metrics_are_per_execution_and_do_not_block():
    from sandbox_harness.common.observability.observability import ToolObservations
    obs=ToolObservations()
    def call(identity,cmd,error="tool_timeout",execution="a"):
        obs.observe("tool_started",{"tool_use_id":identity,"detail":{"command":cmd}},execution)
        result={"tool_use_id":identity,"is_error":bool(error),"error_code":error}
        obs.observe("tool_finished",result,execution)
        assert "command" not in result and "fingerprint" not in result
        assert result["tool_duration_ms"]>=0
        return result["tool_failure_streak"]
    assert call("a","sandbox-job catalog")==1
    assert call("b","sandbox-job catalog")==2
    assert call("c","sandbox-job job --job-id t")==1
    assert call("d","sandbox-job job --job-id t",execution="b")==1
    assert call("e","sandbox-job catalog","")==0
    assert call("f","sandbox-job catalog")==1


def test_turn_cost_excludes_other_turns_and_tracks_elapsed_failure_time(tmp_path):
    from tools.tool_call_report import report
    path=tmp_path/"tools.jsonl"
    path.write_text("\n".join(json.dumps({"signal":"log","event_name":"runtime.tool.finished",
        "event_id":str(i),"attributes":{"updream.turn_id":turn,"updream.operation":"job",
        "updream.duration_ms":ms,"updream.outcome":"failed","updream.tool_failure_streak":i+1}})
        for i,(turn,ms) in enumerate([("one",10),("one",20),("other",40)])))
    costs=report([path],turn_id="one")["job"]
    assert costs["duration_ms"]==costs["failed_ms"]==30
    assert costs["repeated_failures"]==1 and costs["repeated_failure_ms"]==20


def test_deepseek_replayed_result_does_not_close_a_tool_twice():
    def result(state, call, identity, *, text="full", error=False):
        message = {"id": identity, "toolCallId": call, "content": [{"text": text}], "isError": error}
        notification = {"type": "tool/result", "data": {"message": message}}
        value = {"type": "deepseek.notification", "event": {"payload": {"event": notification}}}
        return adapters.normalize_many("deepseek", json.dumps(value), state)

    state = {}
    assert result(state, "a", "1")[0]["kind"] == "tool_finished"
    assert result(state, "b", "1")
    assert result(state, "a", "2")
    assert not result(state, "a", "1", text="shortened")
    assert result(state, "a", "1", error=True)[0]["payload"]["is_error"]
    assert not result(state, "a", "1", text="shortened", error=True)
    assert result({}, "a", "1")
    for call, identity in (("a", ""), ("", "1"), ("a", None)):
        assert result(state, call, identity)
        assert result(state, call, identity)


def test_media_shape_and_gateway_availability_are_independent(gateway, monkeypatch, capsys):
    args = ["prepare", "video", "--model", "pixverse-v7", "--generation-mode", "first_frame",
            "--reference", '{"role":"first_frame","usage":"composition","project_path":"assets/duo.jpg"}',
            "--parameters", '{"duration":3,"generate_audio":false}']
    calls = []

    def send(url, **kwargs):
        calls.append((url, kwargs["json"]))
        if len(calls) == 1:
            return httpx.Response(422, json={"detail": "Media model is not enabled"})
        return httpx.Response(200, json={"id": "draft", "requires_confirmation": True})

    monkeypatch.setattr(httpx, "post", send)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: pytest.fail("unexpected catalog request"))
    assert media_cli.main([*args, "--validate"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "valid": True, "submitted": False, "scope": "request_contract", "reference_files_checked": False}
    for invalid in ([*args[:-1], '{"duration":1}'], ["prepare", "video", "--model", "not-registered"]):
        with pytest.raises(SystemExit) as exc:
            media_cli.main(invalid)
        assert exc.value.code == 2
        assert json.loads(capsys.readouterr().err)["error_code"] == "tool_input_invalid"
    assert not calls
    assert media_cli.main(args) != 0
    assert len(calls) == 1
    assert media_cli.main(args) == 0
    assert len(calls) == 2 and calls[0] == calls[1]
    assert calls[0][0].endswith("/v1/media/drafts")
    assert calls[0][1]["references"][0]["project_path"] == "assets/duo.jpg"


@pytest.mark.parametrize('tool', ['media', 'job'])
def test_reference_failure_keeps_only_measured_dimensions(tool, monkeypatch):
    from sandbox_runtime import tool_io
    detail = dict(code='media_reference_video_dimensions_invalid', width=832, height=468,
                  video_index=1, min_pixels=407696, max_pixels=8295044, min_side=300, max_side=6000,
                  min_ratio=0.4, max_ratio=2.5)
    monkeypatch.setattr(tool_io, '_active', __import__('contextvars').ContextVar('tool', default=tool))
    for value in [dict(detail, path='private', hint='private'), dict(detail, width='private'),
                  dict(detail, height=True), dict(detail, min_ratio=float('nan'))]:
        with pytest.raises(tool_io.ToolFailure) as caught:
            tool_io.reject(422, {}, json.dumps({'detail': value}))
        receipt = caught.value.receipt
        assert receipt['code'] == detail['code'] and not receipt['retryable']
        assert 'private' not in json.dumps(receipt)
        if 'path' in value:
            assert receipt['reference'] == {k: v for k, v in detail.items() if k != 'code'}
        else:
            assert 'reference' not in receipt
