"""Isolation-only RF gates. No production service selection or model invocation."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

import httpx
from websockets.asyncio.client import connect

ROOT=Path(__file__).resolve().parents[1]
HARNESS=('codex','claude','deepseek')
NAMES=('vela-reference','vela-cast','vela-research','vela-template','vela-shot-plan',
       'vela-screenwriting','vela-cut-review')


def require(ok,reason):
    if not ok:
        raise AssertionError(reason)


def candidate():
    digest=hashlib.sha256()
    for folder in ['runtime','src','modules','web/src']:
        for p in sorted((ROOT/folder).rglob('*')):
            if p.is_file() and not p.is_symlink() and '__pycache__' not in p.parts and p.suffix not in ('.pyc','.pyo'):
                digest.update(str(p.relative_to(ROOT)).encode()+b'\0'+hashlib.sha256(p.read_bytes()).digest())
    for name in ['run_real_reference.py','reference_sandbox_probe.py','test_reference_http.py']:
        digest.update((ROOT/'tests'/name).read_bytes())
    return digest.hexdigest()


def bundles(directory,enabled):
    outputs=[]
    for kind in ['code','content']:
        script='build_runtime_code_bundle.py' if kind=='code' else 'build_runtime_bundle.py'
        args=[sys.executable,'-B',str(ROOT/'runtime'/script),'--output-dir',str(directory/kind)]
        if enabled:
            args.append('--with-reference')
        # Do not pass provider configuration to packaging subprocesses.
        env={'PATH':os.environ['PATH'],'TMPDIR':str(directory),'PYTHONDONTWRITEBYTECODE':'1'}
        outputs.append(json.loads(subprocess.check_output(args,cwd=ROOT,env=env,stderr=subprocess.PIPE)))
    code,content=outputs
    digests=content.get('reference_skill_digests',{})
    require(set(digests)==(set(NAMES) if enabled else set()),'unexpected_skill_set')
    return code['sha256'],content['sha256'],digests


async def probe(client,sandbox,mode,harness,marker):
    session=await client.create_terminal(sandbox,cwd='/workspace/project',command='/bin/bash')
    sid=session['session_id']
    try:
        url,headers=await client.terminal_endpoint(sandbox,sid,since=0)
        async with connect(url,additional_headers=headers,proxy=None,open_timeout=15) as ws:
            command=f'python assets/reference_sandbox_probe.py {mode} {harness} {marker}; exit $?\n'
            await ws.send(b'\0'+command.encode())
            transcript=bytearray()
            async with asyncio.timeout(90):
                async for packet in ws:
                    if isinstance(packet,bytes) and packet[:1]==b'\x03':
                        transcript.extend(packet[9:])
                        require(len(transcript)<32768,'probe_overflow')
                    elif isinstance(packet,str):
                        message=json.loads(packet)
                        if message.get('type')=='exit':
                            passed=('RF_PASS_'+marker).encode() in transcript
                            if not passed:
                                import re
                                reason=re.search(rb'RF_FAILURE_([a-zA-Z0-9_]+)',transcript)
                                raise AssertionError(reason[1].decode() if reason else 'probe_no_result')
                            require(message.get('exit_code')==0,'probe_exit')
                            return
            raise AssertionError('probe_eof')
    finally:
        await client.delete_terminal(sandbox,sid)


async def cloud(number,folder,report):
    from run_real_parallel_protocol import load_platform_settings
    from sandbox_harness.common.contracts.domain import Harness
    from sandbox_harness.common.contracts.sandbox_contracts import SandboxCreateRequest,SandboxScope
    from sandbox_harness.common.sandbox.runtime import RuntimeClient
    from sandbox_harness.common.sandbox.sandbox_factory import (
        build_profile_resolver,build_sandbox_backend,primary_provider_releases)
    harness=HARNESS[(number-1)%3]
    kind=Harness(harness)
    modes=[['off','on','off'],['video'],['images']][(number-1)//3]
    versions={flag:bundles(folder,flag) for flag in set(m!='off' for m in modes)}
    identity='rf'+str(number)+'-'+uuid.uuid4().hex[:18]
    settings=load_platform_settings().model_copy(update={'namespace':identity})
    require(settings.backend=='aliyun','aliyun_required')
    backend=build_sandbox_backend(settings)
    report.update(layer='aliyun_runtime',harness=harness,namespace=identity,steps=[],model_called=False)
    sandbox=None
    try:
        releases=primary_provider_releases(settings,'aliyun')
        release=releases[kind]
        profile=build_profile_resolver(settings,backend,releases).resolve(kind,release.ref,
            profile_id='primary-full-cpu-'+harness,revision=release.revision)
        request=SandboxCreateRequest(harness=kind,profile=profile,environment={},
            ttl_seconds=min(600,settings.sandbox_timeout_seconds),allocation_id=identity)
        client=RuntimeClient(timeout_seconds=settings.sandbox_timeout_seconds,
            bundle_dir=folder/'content',code_bundle_dir=folder/'code',
            staging_root=folder/'downloads',backend=backend)
        report['stage']='create'
        sandbox=await backend.create(request)
        sandbox.thread_id=identity
        route=backend.runtime_route(sandbox)
        report['image_revision']=release.revision
        for index,mode in enumerate(modes):
            turn=f'{identity}-{index}'
            sandbox.turn_id=turn
            code,content,digests=versions[mode!='off']
            report['stage']='inject_'+mode
            await client.inject(sandbox,capability_token='isolated-rf-no-model-access',
                gateway_url=route.gateway_url,proxy_url=route.proxy_url,harness=harness,model='rf-no-model',
                runtime_profile_id='primary-full-cpu',skill_ids=sorted(digests),skill_digests=digests,
                logical_thread_id=identity,logical_turn_id=turn,runtime_code_bundle_digest=code,
                runtime_bundle_digest=content)
            report['stage']='probe_'+mode
            await client.put_project_file(sandbox,'assets/reference_sandbox_probe.py',
                (ROOT/'tests/reference_sandbox_probe.py').read_bytes(),'text/plain')
            await probe(client,sandbox,mode,harness,uuid.uuid4().hex)
            report['steps'].append(dict(mode=mode,code=code,content=content,skills=len(digests)))
    finally:
        try:
            if sandbox is not None:
                await backend.delete(sandbox)
            rows=await backend.list_owned(SandboxScope(identity))
            require(not rows,'sandbox_cleanup_incomplete')
            report['cleanup']=True
        finally:
            await backend.aclose()


async def cut_sample(repo,folder,report):
    from sandbox_harness.common.storage.objects import ObjectStore
    from sandbox_harness.services.reference_service.details import extract_member

    objects=ObjectStore(folder/'objects')
    page=await repo.search(query='',types=['blueprint'],limit=20,owner_id='sample',thread_id='cut')
    for row in page['items']:
        identity=dict(snapshot_id=page['snapshot_id'],item_id=row['item_id'],version=row['version'])
        detail=await repo.resolve(**identity)
        videos={m['id'] for m in detail['media'] if m['format'] in ('mp4','mov','webm')}
        for variant in detail['variants']:
            sequence=list(dict.fromkeys(s['media_id'] for s in variant['shots'] if s['media_id'] in videos))
            if len(sequence)>=4:
                break
        else:
            continue
        break
    else:
        raise AssertionError('four_shots_required')

    def ffmpeg(*args,data=None):
        return subprocess.run(['ffmpeg','-nostdin','-v','error','-threads','1',*args],
            cwd=folder,input=data,capture_output=True,check=True,timeout=20).stdout

    # Equal-length excerpts make single-shot changes independently verifiable.
    frames=6
    shot_size=320*180*3//2*frames
    shots=[]
    for index,key in enumerate(sequence[:4]):
        digest,member=await repo.export_source(**identity,member_id=key)
        require(member['size']<=64*1024**2,'clip_too_large')
        src=folder/f'clip-{index}.{member["format"]}'
        with extract_member(objects,digest,key,maximum=member['size']) as stream:
            src.write_bytes(stream.read())
        require(src.stat().st_size==member['size'],'clip_incomplete')
        pixels=ffmpeg('-protocol_whitelist','file','-f','matroska' if member['format']=='webm' else 'mov',
            '-i',src,'-an','-vf','scale=320:180:force_original_aspect_ratio=decrease,pad=320:180:(ow-iw)/2:(oh-ih)/2',
            '-frames:v',str(frames),'-pix_fmt','yuv420p','-f','rawvideo','pipe:1')
        require(len(pixels)==shot_size,'clip_frames')
        shots.append(pixels)

    def render(name,order):
        raw=b''.join(shots[i] for i in order)
        ffmpeg('-f','rawvideo','-pix_fmt','yuv420p','-s','320x180','-r','12','-i','pipe:0',
               '-an','-c:v','ffv1','-threads','1',name,data=raw)
        decoded=ffmpeg('-i',name,'-an','-pix_fmt','yuv420p','-f','rawvideo','pipe:1')
        require(decoded==raw,'render_roundtrip')
        return [decoded[i:i+shot_size] for i in range(0,len(decoded),shot_size)]

    first=render('first.mkv',[0,1,2])
    second=render('second.mkv',[0,3,2])
    changed=[i for i,(a,b) in enumerate(zip(first,second),1) if a!=b]
    require(changed==[2],'single_edit')
    report.update(sources=4,versions=2,frames_per_version=3*frames,fps=12,changed_shots=changed)


def pack_samples(folder):
    from zipfile import ZipFile
    source=Path(os.environ.get('VELA_RF_CACHE','/data3/wujing02/vangogh2/.data/personal-runtime/wj02_vg2/material-library')).resolve()
    paths={p.parent.name:p for p in sorted(source.glob('process-*/packages/*/*/manifest.json'))
           if not p.is_symlink() and p.resolve().is_relative_to(source)}
    require(0<len(paths)<=500,'missing_or_oversized_samples')
    archive=folder/'samples.zip'
    rows=[dict(format='updream.material-export/v1',scope='all',revision=1,total=len(paths))]
    total=0
    with ZipFile(archive,'w') as batch:
        for n,path in enumerate(paths.values(),1):
            require(path.stat().st_size<=8*1024**2,'sample_size')
            meta=json.loads(path.read_bytes())
            kind=('blueprint' if 'blueprint_id' in meta else
                  'squad' if meta.get('entry_type')=='多人小队' else 'character')
            item=folder/'item.zip'
            with ZipFile(item,'w') as part:
                part.writestr('library.json',json.dumps(dict(kind=kind,slug='sample')))
                for f in sorted(path.parent.rglob('*')):
                    rel=f.relative_to(path.parent)
                    if (not f.is_file() or f.is_symlink() or any(t.startswith('.') for t in rel.parts)
                            or f.suffix.lower() not in {'.json','.md','.png','.jpg','.jpeg','.webp','.wav',
                                                        '.mp4','.mov','.webm','.mp3','.m4a'}):
                        continue
                    total+=f.stat().st_size
                    require(f.resolve().is_relative_to(source) and total<=2*1024**3,'sample_boundary')
                    part.write(f,'files/'+rel.as_posix())
            with item.open('rb') as fp:
                digest=hashlib.file_digest(fp,'sha256').hexdigest()
            entry=f'{kind}/{n}.zip'
            rows.append(dict(path=entry,id=f'{n:032x}',version=1,title='sample',kind=kind,
                             size=item.stat().st_size,sha256=digest))
            batch.write(item,entry)
        batch.writestr('manifest.jsonl','\n'.join(json.dumps(row) for row in rows))
    return archive,total


async def snapshots(folder,report,*,edit=False):
    import asyncpg
    from check_engineering_standards import disposable_postgres
    from sandbox_harness.services.reference_service.sync import stage
    from sandbox_harness.services.reference_service.repository import Catalog,migrate
    archive,total=pack_samples(folder)
    summary,items=stage(archive,folder/'objects')
    report.update(counts=summary['counts'],repacked_fixture=True,bytes=total)
    with disposable_postgres() as (_,db):
        conn=await asyncpg.connect(db('sample_catalog').replace('+asyncpg',''))
        try:
            await migrate(conn)
            repo=Catalog(conn)
            await repo.activate(summary['sha256'],1,'all',items,permit=lambda:True)
            if edit:
                await cut_sample(repo,folder,report)
                return
            found=0
            for item in items:
                result=await repo.search(query=item['title'],types=[item['kind']],limit=20,
                                         owner_id='sample',thread_id='sample')
                require(any(r['item_id']==item['item_id'] for r in result['items']),'sample_recall')
                found+=1
            links=sum(bool(s['media_id']) for item in items for v in item['details']['variants'] for s in v['shots'])
            require(len(summary['counts'])==3 and links>0,'sample_coverage')
            report.update(title_hits=found,shot_links=links)
        finally:
            await conn.close()


async def fault(status):
    from sandbox_harness.services.reference_service.sources import SearchSources,SourceFailure,Lookup
    release=asyncio.Event()
    writers=set()
    calls=[]
    async def reply(reader,writer):
        writers.add(writer)
        try:
            await reader.readuntil(b'\r\n\r\n')
            calls.append(time.monotonic())
            if len(calls)==1:
                if status:
                    writer.write(f'HTTP/1.1 {status} Failure\r\nContent-Length: 200\r\n\r\n'.encode())
                    await writer.drain()
                await release.wait()
            else:
                body=b'{"status":"completed","output":[],"result":[]}'
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body)
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
            writers.discard(writer)
    server=await asyncio.start_server(reply,'127.0.0.1',0)
    address=f'http://127.0.0.1:{server.sockets[0].getsockname()[1]}/test'
    class Local(SearchSources):
        def request(self,lookup):
            return httpx.Request('GET',address)
    sources=Local(concurrency=1)
    query=Lookup(query='test',source='web' if status else 'bilibili')
    expected={403:'reference_source_rejected',429:'reference_source_limited'}.get(
        status,'reference_source_unavailable')
    try:
        async with asyncio.timeout(3 if status else 9):
            try:
                await sources.lookup(query)
            except SourceFailure as exc:
                require(exc.args==(expected,),'failure_category')
                failed_at=time.monotonic()
            else:
                raise AssertionError('expected_failure')
            require(await sources.lookup(query)==[] and not release.is_set() and len(calls)==2,'blocked_slot')
            if not status:
                require(failed_at-calls[0]>=5.5,'premature_timeout')
            return dict(status=status or 'first_byte_timeout',error=expected,
                        failure_ms=round((failed_at-calls[0])*1000,2),
                        next_after_failure_ms=round((calls[1]-failed_at)*1000,2))
    finally:
        release.set()
        server.close()
        await server.wait_closed()
        async with asyncio.timeout(3):
            while writers:await asyncio.sleep(.01)


async def local(number,folder,report):
    report.update(stage='local',layer='isolated_local_infrastructure',model_called=False)
    if number in (10,15):
        await snapshots(folder,report,edit=number==15)
    elif number==11:
        env={**os.environ,'TMPDIR':str(folder),'PYTHONDONTWRITEBYTECODE':'1'}
        runner=subprocess.run([sys.executable,'-B',str(ROOT/'tests/run_reference_checks.py'),'--http-only'],
            cwd=ROOT,env=env,capture_output=True,timeout=90)
        require(runner.returncode==0 and b'1 passed' in runner.stdout,'catalog_http_failure')
        report.update(postgres=True,redis=True,job_worker=True,external_transport='simulated')
    else:
        statuses={12:[500],13:[403,429,408,302],14:[None]}[number]
        report['attempts']=[await fault(status) for status in statuses]
    report['cleanup']=True


async def run(case,report_path):
    number=int(case[2:])
    require(case==f'RF{number:02d}' and 1<=number<=15,'invalid_case')
    started=time.monotonic()
    report=dict(case_id=case,passed=False,verified=False,cleanup=False,stage='preflight',
        candidate=candidate(),base_revision=subprocess.check_output(
            ['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip())
    report_path.parent.mkdir(parents=True,exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=ROOT/'.data',prefix='rf-') as temp:
            if number<=9:
                await cloud(number,Path(temp),report)
            else:
                await local(number,Path(temp),report)
        report.update(verified=True,passed=report['cleanup'],stage='complete')
    except Exception as exc:
        report['reason']=str(exc) if isinstance(exc,AssertionError) and str(exc).isidentifier() else type(exc).__name__
        if isinstance(exc,httpx.HTTPStatusError):
            report['status_code']=exc.response.status_code
    finally:
        report['seconds']=round(time.monotonic()-started,3)
        tmp=report_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(report,indent=2)+'\n')
        tmp.replace(report_path)
        print(json.dumps(report),flush=True)
    return report['passed']


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--case',required=True)
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    raise SystemExit(not asyncio.run(run(args.case,args.report)))
