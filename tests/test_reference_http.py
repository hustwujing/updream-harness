"""HTTP path from an isolated browser session through signed RPC to a disposable catalog."""
import asyncio
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
import threading
import time
import uuid

import pytest
import uvicorn
from fastapi.testclient import TestClient

from test_job_api import settings, create_app
from sandbox_harness.common.catalog.reference_client import ReferenceClient, ExportRequest, ReferenceUnavailable
from reference_packages_fixture import export, archive
from sandbox_harness.services.reference_service.main import create_app as create_catalog, ServiceSettings
from sandbox_harness.services.reference_service.sync import execute


def via_runtime(tmp_path,monkeypatch,cfg,gateway_key,owner,thread,turn,selected):
    from sandbox_harness.common.contracts.domain import Harness
    from sandbox_harness.common.security.capability import CapabilityCodec
    from sandbox_harness.services.sandbox_gateway.gateway import create_gateway
    from sandbox_harness.common.configuration.databases import DatabaseSettings

    # Always select disposable authorities, even in a configured operator shell.
    for name in DatabaseSettings.model_fields:
        monkeypatch.delenv('SANDBOX_HARNESS_'+name.upper(),raising=False)
    for harness in Harness:
        monkeypatch.setenv('SANDBOX_HARNESS_UPSTREAM_'+harness.value.upper()+'_KEY','fixture')
    monkeypatch.setattr(ReferenceClient,'configured',lambda name:ReferenceClient(cfg,name,gateway_key))
    local=settings(tmp_path).model_copy(update={'redis_url':os.environ['REFERENCE_TEST_REDIS'],
        'gateway_signing_key':uuid.uuid4().hex,'gateway_bind_host':'127.0.0.1','gateway_proxy_port':0})
    gateway=create_gateway(local)
    token,_=CapabilityCodec.from_settings(local).issue(thread_id=thread,turn_id=turn,
        sandbox_id='test-sandbox',harness=Harness.CODEX,model='gpt-5.6',routes=list(cfg.routes(owner)),
        ttl_seconds=90,max_requests=24,max_public_requests=1,token_budget=1)
    path=tmp_path/'fixture-token'
    path.write_text(token)
    path.chmod(0o600)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0))
        url='http://127.0.0.1:'+str(listener.getsockname()[1])
        server=uvicorn.Server(uvicorn.Config(gateway,access_log=False,log_level='warning',ws='none'))
        worker=threading.Thread(target=server.run,kwargs={'sockets':[listener]},daemon=True)
        worker.start()
        try:
            for _ in range(120):
                if server.started:break
                time.sleep(.05)
            assert server.started
            def cli(*args,expected=0):
                root=Path(__file__).resolve().parents[1]
                proc=subprocess.run([sys.executable,'-B',str(root/'runtime/reference/reference_cli.py'),*args],
                    cwd=tmp_path,timeout=12,capture_output=True,env={'PYTHONPATH':str(root/'src'),
                        'HARNESS_CAPABILITY_TOKEN_FILE':str(path),'HARNESS_GATEWAY_URL':url,
                        'TMPDIR':str(tmp_path),'PATH':os.environ['PATH']})
                assert proc.returncode==expected,('cli_error',proc.returncode,len(proc.stdout))
                return json.loads(proc.stdout)
            assert cli('--sources')['sources']==list(cfg.search_sources())
            cfg.reference_search_backends="web"
            assert cli('--research','bilibili','--query','test','--request-id',uuid.uuid4().hex,expected=1)=={'error_code':'reference_source_disabled'}
            assert cli('--video','av42',expected=1)=={'error_code':'reference_source_disabled'}
            cfg.reference_search_backends="web,bilibili"
            page=cli('--query','别名','--type','character')
            assert page['items'][0]['item_id']==selected['item_id']
            detail_args=['--detail',selected['snapshot_id'],selected['item_id'],'1']
            detail=cli(*detail_args)
            assert detail['title']=='角色一'
            member=detail['media'][0]['id']
            assert cli('--detail',selected['snapshot_id'],selected['item_id'],'2',
                       '--prepare-import',member,expected=1)=={'error_code':'reference_cursor_stale'}
            async def unavailable(*args):
                raise ReferenceUnavailable('reference_catalog_unavailable')
            with monkeypatch.context() as failure:
                failure.setattr(ReferenceClient, 'resolve', unavailable)
                assert cli(*detail_args,'--prepare-import',member,expected=1)=={'error_code':'reference_unavailable'}
            prepared=cli(*detail_args,'--prepare-import',member)
            assert prepared['state']=='AWAITING_CONFIRMATION'
            assert cli(*detail_args,'--prepare-import',member)==prepared
            for source in ['bilibili_web','bilibili_opus_web','douyin','xiaohongshu']:
                indexed=cli('--research',source,'--query','example','--request-id',uuid.uuid4().hex)
                assert indexed['state']=='AWAITING_CONFIRMATION'
            query=['--research','web','--query','example','--request-id',uuid.uuid4().hex]
            research=cli(*query)
            assert cli(*query)==research
            assert cli(*query[:3], 'changed', *query[4:],expected=1)=={'error_code':'reference_request_conflict'}
            info=cli('--video','https://www.bilibili.com/video/av42?p=2')
            assert info['cid']==4 and info['page']==2 and info['part']=='second'
            clip=cli('--video','av42','--page','2','--prepare-clip','4','1000','2000')
            assert clip['state']=='AWAITING_CONFIRMATION'
            cfg.reference_switch_file.write_text('off')
            try:
                assert cli('--query','x',expected=1)=={'error_code':'reference_unavailable'}
            finally:
                cfg.reference_switch_file.write_text('on')
            return prepared,research,clip
        finally:
            server.should_exit=True
            worker.join(8)
            path.unlink(missing_ok=True)
            assert not worker.is_alive()


@pytest.mark.skipif(not (os.getenv('REFERENCE_HTTP_TEST_DSN') and os.getenv('REFERENCE_TEST_REDIS')),
                    reason='requires disposable database and cache')
def test_read_catalog_over_http(tmp_path,monkeypatch):
    flag=tmp_path/'enabled'
    flag.write_text('on')
    key=uuid.uuid4().hex
    dsn=os.environ['REFERENCE_HTTP_TEST_DSN']
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0))
        for name,value in dict(ENABLED='true',SWITCH_FILE=flag,PORT=listener.getsockname()[1],
            DATABASE_URL=dsn, MIGRATION_DATABASE_URL=dsn,IMPORT_DATABASE_URL=dsn,API_KEY=key,
            OBJECT_ROOT=tmp_path/'store',NONCE_REDIS_URL=os.environ['REFERENCE_TEST_REDIS']).items():
            monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_'+name,str(value))
        asyncio.run(execute('migrate',None))
        import io
        from PIL import Image
        image=io.BytesIO()
        Image.new('RGB',(1280,720),'orange').save(image,'PNG')
        payload=image.getvalue()
        material=archive([('library.json','{"kind":"character"}'),
            ('files/manifest.json','{"schema_version":"template.character/v2","canonical_name":"角色一","pack_id":"demo","aliases":["别名"]}'),
            ('files/image.png',payload)])
        asyncio.run(execute('publish',export(tmp_path,[('character',material)])))
        reader=ReferenceClient.configured('api')
        monkeypatch.setattr(ReferenceClient,'configured',lambda name:reader)
        api=create_app(settings(tmp_path))
        with TestClient(api) as browser:
            thread=browser.post('/api/threads',json={'harness':'codex','model':'gpt-5.6',
                'reasoning_level':'standard','title':'catalog'}).json()['id']
            owner=browser.portal.call(api.state.store.owner_id_for_thread,thread)
            assert 'reference_catalog' not in browser.get('/api/session').json()
            flag.write_text('authenticated')
            assert not browser.get('/api/session').json().get('reference_catalog')
            assert not browser.get('/api/session',headers={'x-updream-ingress':'wj'}).json().get('reference_catalog')
            assert browser.post(f'/api/threads/{thread}/references/search',json={'query':'x'}).status_code==404
            flag.write_text('on')
            reader.switch.reference_owners=owner
            worker_key=uuid.uuid4().hex
            reader.switch.reference_search_limit=1
            reader.switch.reference_search_backends='web'
            cfg=ServiceSettings(reference_owners=owner,reference_search_limit=1,
                reference_search_backends='web,bilibili',reference_web_key='fixture',
                reference_bili_source='test',reference_bili_key='test',reference_bili_secret='test')
            from sandbox_harness.services.reference_service import video
            async def station(path,params,detail):
                if path.endswith('/detail'):
                    return {'View':dict(aid=42,bvid='BV13X4y1y7o9',title='Example',owner={'name':'demo'},
                        pages=[dict(page=1,cid=3,duration=2,part='first'),dict(page=2,cid=4,duration=2,part='second')])}
                if path.endswith('/pagelist'):
                    return [dict(page=1,cid=3,duration=2),dict(page=2,cid=4,duration=2)]
                assert params['cids']==4
                return {'aigc_material_map':{'4':{'download_url':'https://example.bilivideo.com/test.mp4'}}}
            downloads=[]
            async def media(self,url,target,bvid,selection,allowed):
                downloads.append(1)
                subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=blue:s=160x90:d=2',
                    '-threads','1','-f','mp4',str(target)],check=True,timeout=12)
            monkeypatch.setattr(video,'station_json',station)
            monkeypatch.setattr(video.VideoService,'download',media)
            gateway_key=uuid.uuid4().hex
            catalog=create_catalog(cfg,keys={'api':key,'job-worker':worker_key,'gateway':gateway_key})
            server=uvicorn.Server(uvicorn.Config(catalog,access_log=False,log_level='warning',ws='none'))
            worker=threading.Thread(target=server.run,kwargs={'sockets':[listener]},daemon=True)
            worker.start()
            try:
                for _ in range(100):
                    if server.started:break
                    time.sleep(.05)
                assert server.started
                assert browser.get('/api/session').json()['reference_catalog']
                path=f'/api/threads/{thread}/references/'
                result=browser.post(path+'search',json={'query':'别名'})
                assert result.status_code==200
                page=result.json()
                selected=dict(snapshot_id=page['snapshot_id'],item_id=page['items'][0]['item_id'],version=1)
                detail=browser.post(path+'resolve',json=selected)
                assert detail.status_code==200 and detail.json()['title']=='角色一'
                assert browser.post(path+'resolve',json={**selected,'version':2}).status_code==409
                async def read_member():
                    request=ExportRequest(**selected,member_id=detail.json()['media'][0]['id'],owner_id=owner,
                                          thread_id=thread,job_id='c'*32,generation=1)
                    worker_client=ReferenceClient(cfg,'job-worker',worker_key)
                    async with worker_client.export(request,len(payload)) as (member,chunks):
                        assert member.format=='png'
                        assert b''.join([chunk async for chunk in chunks])==payload
                    with pytest.raises(ReferenceUnavailable):
                        async with worker_client.export(request,len(payload)-1):
                            pytest.fail('oversized member reached consumer')
                member_request=dict(**selected,member_id=detail.json()['media'][0]['id'])
                assert 'sha256:' not in detail.text
                preview=browser.post(path+'preview',json=member_request)
                assert preview.status_code==200 and preview.headers['content-type']=='image/jpeg'
                assert preview.headers['cache-control']=='no-store'
                assert preview.content!=payload and Image.open(io.BytesIO(preview.content)).format=='JPEG'
                assert browser.post(path+'preview',json={**member_request,'version':2}).status_code==409
                asyncio.run(read_member())
                from sandbox_harness.services.job_worker.reference_import import ReferenceImportAdapter
                from sandbox_harness.common.execution.job_worker import JobWorker
                import hashlib
                api.state.broker._schedule=lambda _:None
                turn=browser.post(f'/api/threads/{thread}/turns',
                    json=dict(message='test',idempotency_key='reference-http-1')).json()['id']
                body=dict(**selected,member_id=detail.json()['media'][0]['id'],turn_id=turn)
                stale=browser.post(path+'import',json={**body,'version':2})
                assert stale.status_code==409 and stale.json()['detail']=='reference_cursor_stale'
                async def unavailable(*args):
                    raise ReferenceUnavailable('reference_catalog_unavailable')
                with monkeypatch.context() as failure:
                    failure.setattr(ReferenceClient,'resolve',unavailable)
                    unavailable_result=browser.post(path+'import',json=body)
                    assert unavailable_result.status_code==503 and unavailable_result.json()['detail']=='reference_unavailable'
                draft=browser.post(path+'import',json=body).json()['draft']
                assert draft['state']=='AWAITING_CONFIRMATION'
                confirmed=browser.post('/api/job-group-drafts/'+draft['id']+'/confirm',
                    headers={'X-Draft-Version':draft['request_digest']})
                assert confirmed.status_code==200
                job_id=confirmed.json()['jobs'][0]['id']
                async def consume():
                    core=api.state.store.core
                    adapter=ReferenceImportAdapter(settings(tmp_path),core,api.state.objects,
                        client=ReferenceClient(cfg,'job-worker',worker_key))
                    runner=JobWorker(core,{'reference.import':adapter},node_id='node')
                    assert await runner.run_once()>=1
                    job=await core.get_job(job_id)
                    assert job.state=='SUCCEEDED',job.result.get('error_code')
                    files=await core.current_project_files(thread,owner)
                    assert len(files)==1 and files[0].sha256==hashlib.sha256(payload).hexdigest()
                    assert files[0].path.startswith('artifacts/jobs/'+job_id+'/')
                    from dataclasses import asdict
                    from sandbox_harness.common.catalog.media_catalog import DEFAULT_MEDIA_CATALOG,MediaCatalog
                    from sandbox_harness.common.catalog.media_references import resolve_media_references
                    from sandbox_harness.common.contracts.domain import MediaReferenceInput
                    reference=MediaReferenceInput(project_path=files[0].path,role='first_frame',usage='composition')
                    with pytest.raises(ValueError):
                        await resolve_media_references(core,api.state.objects,thread,'other-owner',[reference])
                    resolved=await resolve_media_references(core,api.state.objects,thread,owner,[reference])
                    assert resolved[0]['sha256']==files[0].sha256 and resolved[0]['width']==1280
                    models=[{**asdict(m),'enabled':True} if m.model=='pixverse-v7' else asdict(m)
                            for m in DEFAULT_MEDIA_CATALOG]
                    media=MediaCatalog(json.dumps(models))
                    for model in ('sed2','happywan','pixverse-v7'):
                        media.validate_parameters('video',model,{'prompt':'subtle movement','duration':5,
                            'resolution':'720p'},generation_mode='first_frame',
                            references=resolved)
                browser.portal.call(consume)
                import httpx
                from sandbox_harness.services.job_worker.reference_import import ResearchAdapter
                attempts=[]
                async def mock_source(req):
                    attempts.append(req.url.host)
                    return httpx.Response(200,json={'status':'completed','output':[
                        {'type':'web_search_call','action':{'sources':[
                            {'title':'source','url':'https://example.com/document?internal=test'}]}}]})
                catalog.state.sources.transport=httpx.MockTransport(mock_source)
                core=api.state.store.core
                pending_import,research,clip=via_runtime(tmp_path,monkeypatch,cfg,gateway_key,owner,thread,turn,selected)
                assert research['state']=='AWAITING_CONFIRMATION' and not attempts
                indexed=[v for v in browser.get('/api/threads/'+thread+'/job-group-drafts').json()
                         if v['jobs'][0]['parameters'].get('source') in ('bilibili_web','bilibili_opus_web','douyin','xiaohongshu')]
                assert len(indexed)==4 and all('网页索引' in row['public_title'] for row in indexed)
                for row in indexed:
                    assert browser.post('/api/job-group-drafts/'+row['id']+'/reject').status_code==200
                assert not attempts
                assert pending_import['draft_id']!=draft['id']
                rejected=browser.post('/api/job-group-drafts/'+pending_import['draft_id']+'/reject')
                assert rejected.status_code==200 and rejected.json()['state']=='REJECTED'
                draft_url='/api/job-group-drafts/'+research['draft_id']
                draft=browser.get(draft_url).json()
                reader.switch.reference_search_backends='bilibili'
                blocked=browser.post(draft_url+'/confirm',headers={'X-Draft-Version':draft['request_digest']})
                assert blocked.status_code==409 and not attempts
                reader.switch.reference_search_backends='web'
                confirmed=browser.post(draft_url+'/confirm',headers={'X-Draft-Version':draft['request_digest']})
                assert confirmed.status_code==200,confirmed.status_code
                repeat=browser.post(draft_url+'/confirm',headers={'X-Draft-Version':draft['request_digest']})
                assert repeat.status_code==200
                assert repeat.json()['jobs'][0]['id']==confirmed.json()['jobs'][0]['id']
                async def process_search():
                    adapter=ResearchAdapter(core,client=ReferenceClient(cfg,'job-worker',worker_key))
                    runner=JobWorker(core,{'reference.discover':adapter},node_id='node')
                    assert await runner.run_once()>=1
                    job=await core.get_job(confirmed.json()['jobs'][0]['id'])
                    assert job.state=='SUCCEEDED',job.result.get('error_code')
                    assert job.result['sources']==[{'title':'source','url':'https://example.com/document'}]
                    budget,=await core.get_budget_reservations_for_group(job.group_id)
                    assert budget.consumed==1
                browser.portal.call(process_search)
                assert attempts==['llmapi.bilibili.co']
                assert not downloads
                clip_url='/api/job-group-drafts/'+clip['draft_id']
                clip_digest=browser.get(clip_url).json()['request_digest']
                headers={'X-Draft-Version':clip_digest}
                assert browser.post(clip_url+'/confirm',headers=headers).status_code==409
                reader.switch.reference_search_backends='web,bilibili'
                accepted=browser.post(clip_url+'/confirm',headers=headers)
                assert accepted.status_code==200 and downloads==[]
                async def collect_clip():
                    from sandbox_harness.services.job_worker.reference_import import VideoClipAdapter
                    adapter=VideoClipAdapter(settings(tmp_path),core,api.state.objects,
                        client=ReferenceClient(cfg,'job-worker',worker_key))
                    runner=JobWorker(core,{'reference.clip':adapter},node_id='clip')
                    assert await runner.run_once()>=1
                    job=await core.get_job(accepted.json()['jobs'][0]['id'])
                    assert job.state=='SUCCEEDED',job.result.get('error_code')
                    files=await core.current_project_files(thread,owner)
                    assert len([f for f in files if f.mime=='video/mp4' and 'analysis-preview-silent' in f.path])==1
                browser.portal.call(collect_clip)
                assert downloads==[1]
                flag.write_text('off')
                assert 'reference_catalog' not in browser.get('/api/session').json()
                assert browser.post(path+'resolve',json=selected).status_code==404
                assert browser.post(path+'preview',json=member_request).status_code==404
                assert browser.get('/api/threads').status_code==200
            finally:
                server.should_exit=True
                worker.join(5)
                assert not worker.is_alive()


@pytest.mark.parametrize("status,body", [
    (409, b'{"detail":"reference_unavailable"}'),
    (409, b'{"detail":"reference_source_disabled"}'),
    (403, b'{"detail":"reference_cursor_stale"}'),
    (409, b'{"detail":["reference_cursor_stale"]}'),
    (409, b'{"detail":"reference_cursor_stale"}' + b' ' * 1024),
    (409, b'private upstream diagnostic'),
    (500, b'{"detail":"reference_request_conflict"}'),
])
def test_reference_cli_rejects_unknown_or_mismatched_errors(status, body):
    import httpx
    import runpy

    cli = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'runtime/reference/reference_cli.py'))
    assert cli['public_reference_error'](httpx.Response(status, content=body)) == 'reference_unavailable'
