import json
import shutil
import subprocess
import httpx
import pytest

from sandbox_runtime import job_cli, media_cli, tool_io
from sandbox_harness.common.contracts.job_contracts import JobState
from sandbox_harness.common.contracts.public_errors import public_job_result
from sandbox_harness.common.observability.observability import ToolObservations, tool_diagnostic
from test_job_activity_projection import setup
from test_job_cli_delegation import catalog, identity


def test_validation_only(monkeypatch,tmp_path,capsys):
    token=tmp_path/'token'
    token.write_text('fixture')
    monkeypatch.setattr(job_cli,'capability_token_file',lambda:token)
    monkeypatch.setenv('HARNESS_GATEWAY_URL','https://invalid.local')
    for key,value in identity().items():
        monkeypatch.setenv(key,value)
    monkeypatch.setattr(httpx,'get',lambda *a,**k:httpx.Response(200,json=catalog()))
    monkeypatch.setattr(httpx,'post',lambda *a,**k:pytest.fail('POST'))
    monkeypatch.setattr(tool_io,'writing',lambda:pytest.fail('write'))
    request={'public_title':'图标','tasks':[{'id':'icons','objective':'Create icons','result_mode':'text'}]}
    for op,body in [('delegate',request),('prepare',job_cli.compile_delegation(request,catalog(),identity()))]:
        assert job_cli.main([op,'--request',json.dumps(body),'--validate'])==0
        assert json.loads(capsys.readouterr().out)['submitted'] is False
    assert media_cli.main(['prepare','image','--model','seedream-5.0','--parameters','{"prompt":"test"}','--validate'])==0
    assert json.loads(capsys.readouterr().out)['submitted'] is False


@pytest.mark.skipif(not shutil.which('ffmpeg'),reason='requires FFmpeg')
def test_render_preflight(monkeypatch,tmp_path):
    monkeypatch.setattr(media_cli,'WORKSPACE',tmp_path)
    source=tmp_path/'input.mp4'
    subprocess.run(['ffmpeg','-loglevel','error','-f','lavfi','-i','color=s=32x32','-frames:v','3',str(source)],check=True)
    args=['preflight','--input',str(source),'--output',str(tmp_path/'out.mp4')]
    assert media_cli.main(args+['--vf','scale=16:16,hflip'])==0
    for extra in [['--vf','movie=private'],['--encoder','unavailable'],['--font','no-such-family-30424']]:
        assert media_cli.main(args+extra)!=0
    assert list(tmp_path.iterdir())==[source]
    source.unlink()
    assert media_cli.main(args)!=0


def test_recovery():
    tracker=ToolObservations()
    def call(command,failed=False,unknown=False):
        tracker.observe('tool_started',{'tool_use_id':'id','detail':{'command':command}},'exec')
        payload={'tool_use_id':'id','is_error':failed,'tool_outcome_unknown':unknown}
        tracker.observe('tool_finished',payload,'exec')
        return payload
    assert call('sandbox-file allocate | jq',True)['tool_operation']=='native'
    call('test',True)
    assert 'tool_recovery_ms' not in call('other')
    assert call('test')['tool_recovery_ms']>=0
    call('test',True,True)
    assert 'tool_recovery_ms' not in call('test')


async def test_child_failure_hint_and_closure(tmp_path):
    store,job=await setup(tmp_path)
    try:
        attempt=await store.claim_job(job.id,'worker','node',30)
        fields=tool_diagnostic({'result':{'stderr':'curl: (22) The requested URL returned error: 403 private'}})
        assert fields=={'error_code':'native_access_denied'}
        assert not tool_diagnostic({'result':'example 403'})
        row=await store.append_job_runtime_activity(job.id,'exec',1,'tool_finished',
            dict(fields,is_error=True,tool_use_id='one'),status='completed')
        assert row['status']=='failed'
        await store.append_job_runtime_activity(job.id,'exec',2,'tool_started',{'tool_use_id':'two'})
        failure={'error_code':'artifact_collection_cardinality_invalid'}
        for _ in range(2):
            view=await store.transition_job(job.id,JobState.FAILED,expected_generation=attempt.generation,result=failure)
            public=public_job_result(view.result,identity=job.id,origin='job-worker')
            assert public['error_code']==failure['error_code']
            assert '尚未确认' in public['error_guidance']
        assert [r['status'] for r in await store.list_job_display_activities(job.id,0,10)]==['failed','interrupted']
    finally:
        await store.close()


def test_only_direct_repeated_writes_are_candidates():
    obs=ToolObservations()
    for command,expected in [('sandbox-job prepare --request {}',True),
                             ('sandbox-job prepare --validate --request {}',False),
                             ('sandbox-job catalog',False)]:
        for n in range(2):
            obs.observe('tool_started',{'tool_use_id':'x','detail':{'command':command}},'a')
            payload={'tool_use_id':'x','is_error':False}
            obs.observe('tool_finished',payload,'a')
            assert bool(payload.get('tool_repeated_write'))==(expected and n==1)


def test_trusted_labels(tmp_path,monkeypatch):
    import traffic_registry
    import os
    import hashlib
    from tools.efficiency_watch import traffic_registry as read_labels
    if os.geteuid()!=0:
        pytest.skip('registry owned by operator')
    root=tmp_path/'.data'
    root.mkdir(mode=0o755)
    monkeypatch.setattr(traffic_registry,'__file__',str(tmp_path/'tests/traffic_registry.py'))
    traffic_registry.record('fixture','fault')
    assert read_labels(root/'tool-traffic.tsv')=={hashlib.sha256(b'fixture').hexdigest():'fault'}
    (root/'tool-traffic.tsv').chmod(0o666)
    with pytest.raises(PermissionError):
        read_labels(root/'tool-traffic.tsv')
