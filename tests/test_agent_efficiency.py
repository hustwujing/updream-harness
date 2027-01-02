import json
from datetime import datetime,timedelta,timezone

import httpx
import pytest

from sandbox_runtime import job_cli,media_cli
from sandbox_runtime.catalog_output import SUMMARY_BYTES,project,encode
from sandbox_runtime.tool_io import ToolFailure
from sandbox_harness.common.observability.observability import ToolObservations
from sandbox_harness.services.sandbox_gateway.gateway import estimate_model_input_tokens
from tools.agent_efficiency_report import outcomes,parallelism,context_usage


def test_summary_bounded_complete_and_scope_preserving():
    source={"capabilities":[{"id":"provider","billable":True,"parameter_schema":{"x":"private"}}],
            "operations":[{"id":f"op-{i}","available":False,"job_template":{"digest":"a"*64}} for i in range(100)],
            "input_artifacts":[{"artifact_id":str(i),"project_path":"路径"*30+str(i)} for i in range(100)]}
    offset=0
    seen=[]
    while offset is not None:
        page=project(source,summary=True,offset=offset)
        assert len(encode(page).encode())<=SUMMARY_BYTES
        assert "private" not in encode(page) and "digest" not in encode(page)
        if offset==0:
            assert {x["section"] for x in page["items"][:3]}==set(source)
            assert page["items"][1]["billable"] is True
        seen.extend((x["section"],x["id"]) for x in page["items"])
        assert page["next_offset"] is None or page["next_offset"]>offset
        offset=page["next_offset"]
    assert len(seen)==len(set(seen))==201
    assert project(source,section="operations",selected_id="op-3")=={"operations":[source["operations"][3]]}
    with pytest.raises(ToolFailure):project(source,section="skills",selected_id="missing")


@pytest.fixture
def capability(tmp_path,monkeypatch):
    token=tmp_path/"token"
    token.write_text("fixture")
    monkeypatch.setenv("HARNESS_CAPABILITY_TOKEN_FILE",str(token))
    monkeypatch.setenv("HARNESS_GATEWAY_URL","https://fixture.invalid")


@pytest.mark.parametrize("module,section,key,selector",[
    (media_cli,"models","model",["--model","entry"]),
    (job_cli,"capabilities","id",["--section","capabilities","--id","entry"]),
])
def test_full_summary_and_exact_details(capability,monkeypatch,capsys,module,section,key,selector):
    catalog={section:[{key:"entry","parameter_schema":{"field":"syntax"}},{key:"other"}]}
    def get(*args,**kwargs):return httpx.Response(200,json=catalog)
    monkeypatch.setattr(httpx,"get",get)
    assert module.main(["catalog"])==0
    assert json.loads(capsys.readouterr().out)==catalog
    assert module.main(["catalog","--summary"])==0
    page=json.loads(capsys.readouterr().out)
    assert page["items"][0]["id"]=="entry" and "parameter_schema" not in page["items"][0]
    assert module.main(["catalog",*selector])==0
    assert json.loads(capsys.readouterr().out)=={section:catalog[section][:1]}


def test_duplicate_delegates_fail_before_rpc(capability,monkeypatch,capsys):
    def unexpected(*args,**kwargs):pytest.fail("unexpected network call")
    monkeypatch.setattr(httpx,"get",unexpected)
    monkeypatch.setattr(httpx,"post",unexpected)
    row={"id":"same","objective":"example","result_mode":"text"}
    assert job_cli.main(["delegate","--request",json.dumps({"tasks":[row,row]})])==1
    assert "distinct id" in capsys.readouterr().err


def test_meter_counts_only_fixed_categories_and_preserves_estimate():
    payload={"instructions":"a"*30,"tools":[{"name":"b"*15}],
             "input":[{"role":"user","content":"sensitive"},
                      {"type":"function_call_output","output":"d"*60},
                      {"role":"user","content":[{"type":"tool_result","content":"123456"}]},
                      {"role":"tool","content":"123456"}]}
    measured={}
    assert estimate_model_input_tokens(payload,2000,breakdown=measured)==estimate_model_input_tokens(payload,2000)
    assert measured["instruction_estimate"]==10 and measured["tool_schema_estimate"]==5
    assert measured["tool_output_estimate"]>=24 and measured["context_meter_valid"]
    assert "sensitive" not in str(measured)
    assert estimate_model_input_tokens({"input":"data:bad"},123,breakdown=measured)==123
    assert measured=={"context_meter_valid":False}


def test_interleaved_repeat_is_bounded_and_success_fences_old_failures(monkeypatch):
    obs=ToolObservations()
    def event(key,success=False):
        obs.observe("tool_started",{"tool_use_id":"id","detail":{"command":"sandbox-job "+key}},"e")
        result={"tool_use_id":"id","is_error":not success,"error_code":"tool_timeout"}
        obs.observe("tool_finished",result,"e")
        return result
    event("catalog");event("inspect")
    row=event("catalog")
    assert row["tool_recent_failures"]==2 and row["tool_failure_streak"]==1
    event("catalog",True)
    assert event("catalog")["tool_recent_failures"]==1
    for i in range(13):event("different"+str(i))
    assert event("catalog")["tool_recent_failures"]==1


def test_parallelism_counts_distinct_jobs_and_excludes_missing_intervals():
    t0=datetime.now(timezone.utc)
    t5,t10,t15=(t0+timedelta(seconds=n) for n in (5,10,15))
    result=parallelism([("g","a","SUCCEEDED",t0,t10),("g","a","SUCCEEDED",t5,t10),
                        ("g","b","SUCCEEDED",t5,t15),("h","c","FAILED",None,None),
                        ("h","d","CANCELLED",None,None)])
    assert result["mean_active_jobs"]==1.333 and result["overlapping_time_fraction"]==.3333
    assert result["overlapping_groups"]==1 and result["incomplete_groups"]==1


def test_report_delimits_missing_and_recovered_turns():
    now=datetime.now(timezone.utc)
    result=outcomes([("a",False,"COMPLETED","",now,5),("b",True,"FAILED","sandbox_not_found",now,10)],
        [("a",False,50,"failed"),("a",False,20,"completed"),("gone",True,100,None)])
    assert result["by_role"]["primary"]["completed_after_model_failure"]==1
    assert result["failure_categories"]=={"sandbox":1}
    assert result["by_role"]["primary"]["p95_resolved_seconds"]==5
    assert result["without_in_scope_turn"]=={"count":1,"tokens":100}


def test_context_summary_deduplicates_and_omits_raw_data(tmp_path):
    from tools.agent_efficiency_report import METERS
    now=datetime.now(timezone.utc)
    value={"signal":"log","event_name":"model.budget.reserved","timestamp":now.isoformat(),
        "attributes":{"updream.model_request_id":"opaque","updream.context_meter_valid":True,
        "updream.operation":"compaction","extra":"private",**{"updream."+k:3 for k in METERS}}}
    path=tmp_path/"log.jsonl"
    path.write_text((json.dumps(value)+"\n")*2)
    result=context_usage([path],now-timedelta(hours=1))
    assert result["measured"]==result["standalone_compactions"]==1
    assert result["tool_output_estimate"]==3 and "private" not in str(result)


def test_job_status_and_catalog_fields_are_opt_in(capability,monkeypatch,capsys):
    job={'id':'abc','state':'FAILED','result':{'error_code':'invalid','error_detail':'internal'}}
    catalog={'capabilities':[{'id':'alpha','kind':'sample','billable':True}]}
    def response(url,**kwargs):
        return httpx.Response(200,json=catalog if url.endswith('catalog') else job)
    monkeypatch.setattr(job_cli.httpx,'get',response)
    assert job_cli.main(['job','--job-id','abc'])==0
    assert json.loads(capsys.readouterr().out)==job
    assert job_cli.main(['job','--job-id','abc','--summary'])==0
    assert json.loads(capsys.readouterr().out)['job']=={
        'id':'abc','state':'FAILED','result_available':True,'error_code':'invalid'}
    assert job_cli.main(['catalog','--summary','--fields','id'])==0
    assert json.loads(capsys.readouterr().out)['items']==[{'section':'capabilities','id':'alpha'}]
    with pytest.raises(SystemExit):
        job_cli.main(['catalog','--summary','--fields','parameter_schema'])


def test_native_repeat_checks_are_scoped_and_do_not_skip_execution():
    observer=ToolObservations()
    def complete(command,body,cwd='/work',fail=False,execution='one'):
        observer.observe('tool_started',{'tool_use_id':'t','name':'shell',
            'detail':{'command':command,'cwd':cwd}},execution)
        result={'tool_use_id':'t','is_error':fail,'result':{'aggregatedOutput':body}}
        observer.observe('tool_finished',result,execution)
        return result
    assert not complete('read','alpha')['tool_repeated']
    assert complete('read','alpha')['tool_unchanged_repeats']==1
    assert complete('read','alpha')['tool_unchanged_repeats']==2
    assert complete('read','beta')['tool_unchanged_repeats']==0
    assert not complete('read','beta','/other')['tool_repeated']
    assert not complete('read','beta',execution='two')['tool_repeated']
    for i in range(3):
        assert complete(str(i),'error',fail=True)['tool_consecutive_errors']==i+1
    assert complete('read','beta')['tool_consecutive_errors']==0


def test_auto_catalog_and_status_keep_full_access(capability,monkeypatch,capsys):
    huge='数据'*5000
    catalog={'capabilities':[{'id':'alpha','parameter_schema':{'description':huge}}]}
    job={'id':'abc','state':'SUCCEEDED','result':{'long':huge}}
    def response(url,**kwargs):
        return httpx.Response(200,json=catalog if url.endswith('catalog') else job)
    monkeypatch.setattr(job_cli.httpx,'get',response)
    for args in (['catalog'],['job','--job-id','abc']):
        assert job_cli.main([*args,'--auto'])==0
        text=capsys.readouterr().out
        assert json.loads(text)['summary'] and huge not in text
        assert job_cli.main(args)==0 and huge in capsys.readouterr().out
    assert job_cli.main(['catalog','--section','capabilities','--id','alpha','--auto'])==0
    assert huge in capsys.readouterr().out
    job['result']={}
    assert job_cli.main(['job','--job-id','abc','--auto'])==0
    assert json.loads(capsys.readouterr().out)==job


@pytest.mark.parametrize("section", ["models", "media_models"])
def test_media_selection_hint_in_both_discovery_paths(section):
    from sandbox_harness.common.catalog.media_catalog import MediaCatalog

    videos = MediaCatalog().public(kind="video")
    page = project({section: videos}, section=section, summary=True)
    rows = {item["id"]: item for item in page["items"]}
    assert "edit_video" in rows["sed2"]["supported_generation_modes"]
    assert "editing" in rows["sed2"]["selection_hint"]
    assert "sed2" in rows["happywan"]["selection_hint"]
    assert all("guidance" not in item and "parameter_schema" not in item for item in rows.values())
    assert len(encode(page).encode()) <= SUMMARY_BYTES


def test_selection_hint_respects_scope_field_filter_and_byte_limit():
    source = {"media_models": [
        {"model": str(i), "guidance": {"summary": value, "other": "hidden"}}
        for i, value in enumerate(["ok", "长" * 90, {"bad": "shape"}, None])],
        "skills": [{"id": "one", "guidance": {"summary": "hidden"}}]}
    page = project(source, summary=True)
    assert [item["selection_hint"] for item in page["items"] if "selection_hint" in item] == ["ok"]
    assert "hidden" not in encode(page)
    assert "selection_hint" not in encode(project(source, summary=True, fields=("kind",)))
    assert project(source, section="media_models", selected_id="0")["media_models"] == source["media_models"][:1]
