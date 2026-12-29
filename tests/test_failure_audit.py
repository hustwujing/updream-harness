import json
import pytest
from tools.failure_audit import correlate,summary


def test_count_once_by_receipt_without_losing_missing_advice():
    rejected={"provider":"ark","error_code":"provider_input_invalid",
              "error_guidance":"adjust size","troubleshooting_id":"a"*32}
    result=summary([rejected,rejected,{"code":"new_unmapped_code","action":"check status"},
                    {"code":"worker_internal_error"},{"error_code":""}])
    assert result["all"]["total"]==3
    assert result["all"]["unknown"]==result["all"]["generic"]==1
    assert result["all"]["percent"]["missing_action"]==33.33
    assert result["ark"]["total"]==1
    assert summary([])["all"]["total"]==0


def test_trace_uses_stable_links_across_services_and_excludes_other_turns(tmp_path):
    ref="b"*32
    def row(service,trace_id=None,**attrs):
        return {"event_name":"fixture.failure","resource":{"service.name":service},
                "trace_id":trace_id,"attributes":{"updream."+k:v for k,v in attrs.items()},
                "body":"secret"}
    records=[
        row("API","trace1",request_id="req1"),
        row("Gateway",execution_id="exec1",model_request_id="model1"),
        row("Runtime",turn_id="turn1",execution_id="exec1"),
        row("PlatformWorker","trace1",turn_id="turn1",thread_id="thread1"),
        row("JobWorker",turn_id="turn1",job_id="job1"),
        row("MediaWorker",job_id="media1",source_job_id="job1",troubleshooting_id=ref),
        row("unrelated",thread_id="thread1",turn_id="turn2",job_id="job2"),
    ]
    path=tmp_path/"events.jsonl"
    path.write_text("".join(json.dumps(x)+"\n" for x in records))
    result=correlate([path],ref)
    assert set(result["services"])=={"API","Gateway","Runtime","PlatformWorker","JobWorker","MediaWorker"}
    assert "secret" not in str(result) and "turn1" not in str(result)
    assert len([r for r in result["matches"] if r["direct"]])==1
    with pytest.raises(ValueError):
        correlate([path],"bad")


def test_model_correlation_with_unambiguous_legacy_header_and_capped_timeline(tmp_path):
    ref='a'*32
    request='b'*32
    header='req_'+'e'*32
    def row(name,**attrs):
        return {'event_name':name,'trace_id':'c'*32,'attributes':{
            'updream.turn_id':'d'*32,'http.response.status_code':400,
            **{'updream.'+k:v for k,v in attrs.items()}}}
    failure=row('model.failure.diagnosed',troubleshooting_id=ref,model_request_id=request,
                reason='invalid_value',source='messages[5].tool_result',error_code='model_tool_result_invalid')
    failure['attributes']['error.type']='secret'
    events=[row('runtime.event.received')]*501+[row('upstream.response.headers',upstream_request_id=header),failure]
    path=tmp_path/'events.jsonl'
    def read():
        path.write_text(''.join(json.dumps(e)+'\n' for e in events))
        return correlate([path],ref)['model_failures'][0]
    result=read()
    assert result['upstream_request_id']==header and result['direct']
    assert result['parameter']=='messages.5.tool_result' and 'secret' not in str(result)
    events.append(row('upstream.response.headers',upstream_request_id='req_'+'f'*32))
    assert not read()['upstream_request_id']
    failure['attributes']['updream.upstream_request_id']=header
    assert read()['upstream_request_id']==header
