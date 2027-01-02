"""Public reference failures across the sandbox, worker and browser boundaries."""
import json

import httpx
import pytest

from runtime.reference import reference_cli as cli, reference_frames as frames
from sandbox_harness.common.observability.observability import tool_diagnostic


@pytest.mark.parametrize('status,body,code,uncertain', [
    (403, {'detail':'reference_source_disabled'}, 'reference_source_disabled', False),
    (409, {'detail':'reference_request_conflict'}, 'reference_request_conflict', False),
    (429, {}, 'reference_rate_limited', True),
    (500, {'detail':'private'}, 'reference_unavailable', True),
    (200, {'draft':{'id':'private'}}, 'reference_invalid_receipt', True),
])
def test_search_draft_receipt_is_bounded(tmp_path, monkeypatch, capsys, status, body, code, uncertain):
    token = tmp_path/'token'
    token.write_text('fixture')
    monkeypatch.setattr(cli, 'capability_token_file', lambda: token)
    monkeypatch.setenv('HARNESS_GATEWAY_URL', 'http://fixture.invalid')
    calls = []
    def respond(url, **kw):
        calls.append(url)
        return httpx.Response(status, json=body, headers={'X-Request-Id':'a'*32},
                              request=httpx.Request('POST',url))
    monkeypatch.setattr(httpx, 'post', respond)
    assert cli.main(['--research','web','--request-id','b'*32,'--query','private']) == 1
    text = capsys.readouterr().out
    result = json.loads(text)
    assert 'private' not in text
    assert result['error_code'] == code and result['retryable'] is False
    assert result['side_effect_state'] == ('unknown' if uncertain else 'none')
    assert result['request_id'] == 'a'*32 and result['action'] and len(calls) == 1
    assert tool_diagnostic({'result':text})['error_code'] == code


def test_frame_input_error_is_not_a_download_failure(monkeypatch, capsys):
    monkeypatch.setattr('sys.argv', ['reference_frames','/private/source.mp4','--count','0'])
    with pytest.raises(SystemExit):
        frames.main()
    text = capsys.readouterr().err
    failure = json.loads(text)
    assert failure['error_code'] in ('reference_count_invalid','reference_input_invalid')
    assert failure['phase']=='input_validation' and 'private' not in text


@pytest.mark.parametrize("status,outcome,code", [
    (403, "", "reference_video_rejected"),
    (409, "part_missing", "reference_video_part_missing"),
    (409, "arbitrary", "reference_video_changed"),
    (422, "", "reference_video_invalid"),
    (502, "", "reference_video_unavailable"),
])
async def test_video_metadata_does_not_report_catalog_staleness(tmp_path, status, outcome, code):
    from sandbox_harness.common.catalog.reference_client import ReferenceClient, ReferenceUnavailable, VideoQuery
    from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
    flag=tmp_path/"flag"
    flag.write_text("on")
    config=ReferenceSwitch(reference_enabled=True,reference_switch_file=flag,reference_owners="owner",
                           reference_search_backends="bilibili", reference_search_limit=1)
    def fail(request):
        return httpx.Response(status, headers={"X-Reference-Outcome":outcome}, content=b'private diagnostic')
    client=ReferenceClient(config,"gateway","k"*32,transport=httpx.MockTransport(fail))
    with pytest.raises(ReferenceUnavailable) as caught:
        await client.video("owner","thread",VideoQuery(video="av42",page=2))
    assert caught.value.args == (code,)


def test_reference_public_messages_agree_with_job_results():
    from sandbox_harness.common.contracts.tool_registry import REFERENCE_FAILURES, ERRORS
    from sandbox_harness.common.contracts.public_errors import public_job_result
    from sandbox_runtime.tool_io import reference_failure

    for code, (phase, reason, action) in REFERENCE_FAILURES.items():
        cli_result = reference_failure("reference",code)
        public = public_job_result({"error_code":code,"error_detail":"private diagnostic"},
                                   identity="job-x",origin="job-worker")
        assert cli_result['phase']==public['failed_phase']==phase
        assert cli_result['message']==public['error_message']==reason
        assert cli_result['action']==public['error_guidance']==action
        assert ERRORS[code]==reason+action and public['troubleshooting_id']
        assert 'private' not in json.dumps(public)
    assert 'private' not in json.dumps(reference_failure("reference","private diagnostic"))


async def test_station_http_success_with_business_failure_is_not_a_zero_hit():
    from sandbox_harness.services.reference_service.sources import Lookup, SearchSources, SourceFailure

    def reply(request):
        return httpx.Response(200, json={'code': -1, 'result': [], 'message': 'private diagnostic'})

    source = SearchSources(bili_key='fixture',bili_secret='fixture',bili_source='fixture',
                           transport=httpx.MockTransport(reply))
    with pytest.raises(SourceFailure) as caught:
        await source.lookup(Lookup(source='bilibili', query='fixture'))
    assert caught.value.phase == 'upstream_failed'
    assert 'private' not in str(caught.value)
