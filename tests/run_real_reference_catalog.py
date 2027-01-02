"""Signed localhost Reference, read-only material samples, disposable Redis/PostgreSQL."""
import argparse
import asyncio
import collections
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import uuid

import asyncpg
import httpx
from redis.asyncio import Redis
import uvicorn

from check_engineering_standards import disposable_postgres
from run_real_reference import pack_samples,require,ROOT
from sandbox_harness.common.catalog.reference_client import (
    ReferenceClient, ReferenceQuery, ReferenceSelection, MemberSelection,
    ReferenceUnavailable, ExportRequest, ResearchRequest)
from sandbox_harness.services.reference_service.main import create_app,ServiceSettings
from sandbox_harness.services.reference_service.repository import Catalog,migrate
from sandbox_harness.services.reference_service.sync import stage
from sandbox_harness.services.reference_service.details import SHARED,extract_member
from sandbox_harness.common.storage.objects import ObjectStore
from reference_packages_fixture import archive,export


def samples(folder):
    source=Path(os.environ.get('VELA_RF_CACHE','/data3/wujing02/vangogh2/.data/personal-runtime/wj02_vg2/material-library')).resolve()
    packages,_=pack_samples(folder)
    root=folder/'objects'
    first,items=stage(packages,root)
    shared=next(p.parent for p in sorted(source.glob('process-*/packages/*/*/styles.json'))
                if all((p.parent/name).is_file() for name in SHARED))
    files=[('library.json','{"kind":"shared","slug":"shared_assets"}')]
    for name in SHARED:
        path=shared/name
        require(not path.is_symlink() and path.resolve().is_relative_to(source)
                and path.stat().st_size<8*1024**2,'shared_boundary')
        files.append(('files/'+name,path.read_bytes()))
    package=export(folder,[('shared',archive(files))],header={'scope':'selected'},
                   change=lambda row:row.update(id='f'*32))
    second,extra=stage(package,root)
    return (first,items),(second,extra)


async def exercise(folder,db,cache,app,settings,clients,report):
    owner='sample'
    thread='sample-thread'
    browser,gateway,worker=clients
    stats=collections.Counter()

    @app.middleware('http')
    async def statuses(request,call_next):
        response=await call_next(request)
        stats[response.status_code]+=1
        return response

    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0))
        settings.reference_port=listener.getsockname()[1]
        server=uvicorn.Server(uvicorn.Config(app,access_log=False,log_level='warning',ws='none'))
        task=asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(8):
                while not server.started:
                    if task.done():
                        await task
                        raise AssertionError('startup')
                    await asyncio.sleep(.04)
            async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{settings.reference_port}',trust_env=False) as probe:
                require((await probe.get('/ready')).status_code==200,'not_ready')
                details=[]
                for idx,kind in enumerate(['character','squad','blueprint','style','preset','subtitle','sound'],1):
                    case=f'RD{idx:02d}'
                    report['active']=case
                    start=time.monotonic()
                    stats.clear()
                    old=await cache.dbsize()
                    rows=await db.fetch("""SELECT v.item_id,v.title,v.version FROM reference_versions v
                        JOIN reference_members m USING(item_id,version)
                        JOIN reference_snapshots s ON s.id=m.snapshot_id
                        WHERE s.active AND NOT v.revoked AND v.kind=$1""",kind)
                    expected={r['item_id'] for r in rows}
                    require(expected,'missing_kind')
                    sequences=[]
                    for client in (browser,gateway):
                        cursor=None
                        ids=[]
                        while True:
                            page=await client.search(owner,thread,ReferenceQuery(query='',types=[kind],cursor=cursor,limit=3))
                            ids.extend(v['item_id'] for v in page['items'])
                            cursor=page['next_cursor']
                            require(len(ids)<=len(expected),'duplicate_page')
                            if not cursor:
                                break
                        require(set(ids)==expected and len(ids)==len(expected),'wrong_members')
                        sequences.append(ids)
                    require(sequences[0]==sequences[1],'ordering')
                    for row in rows:
                        query=ReferenceQuery(query=row['title'],types=[kind],limit=20)
                        hits=await gateway.search(owner,thread,query)
                        require(any(x['item_id']==row['item_id'] for x in hits['items']),'title_search')
                        selection=ReferenceSelection(snapshot_id=hits['snapshot_id'],
                            item_id=row['item_id'],version=row['version'])
                        detail=await browser.resolve(owner,thread,selection)
                        require(detail['kind']==kind and detail['title']==row['title'],'detail')
                        details.append((selection,detail))
                    delta=await cache.dbsize()-old
                    require(delta==stats[200] and set(stats)=={200},'nonce_count')
                    report['results'][case]=dict(kind=kind,count=len(rows),http=dict(stats),nonces=delta,
                        seconds=round(time.monotonic()-start,3),passed=True)
                    print(case,kind,len(rows),delta,flush=True)
                await extra_cases(folder,db,cache,settings,clients,probe,stats,details,report)
                if dist:=os.environ.get('VELA_RF_BROWSER_DIST'):
                    from reference_browser_probe import browser_probe
                    report['active']='RB01'
                    await browser_probe(folder,settings,browser,details,report,Path(dist))
        finally:
            server.should_exit=True
            await asyncio.wait_for(task,10)


async def extra_cases(folder,db,cache,settings,clients,probe,stats,details,report):
    browser,gateway,worker=clients
    owner,thread='sample','sample-thread'
    report['active']='RD08'
    start=time.monotonic()
    stats.clear()
    exported=previews=0
    objects=ObjectStore(folder/'objects')
    for kind in ['character','blueprint','squad']:
        found=False
        for selection,detail in details:
            if detail['kind']!=kind:
                continue
            for entry in sorted(detail['media'],key=lambda e:not e['preview']):
                if entry['size']>64*1024**2:
                    continue
                choice=MemberSelection(**selection.model_dump(),member_id=entry['id'])
                if entry['preview']:
                    picture=await browser.preview(owner,thread,choice)
                    require(picture.startswith(b'\xff\xd8') and len(picture)<=262144,'preview_format')
                    previews+=1
                request=ExportRequest(**choice.model_dump(),owner_id=owner,thread_id=thread,
                    job_id=uuid.uuid4().hex,generation=1)
                digest,member=await Catalog(db).export_source(**choice.model_dump())
                with extract_member(objects,digest,entry['id'],maximum=entry['size']) as stream:
                    expected=hashlib.file_digest(stream,'sha256').digest()
                result=hashlib.sha256()
                async with worker.export(request,entry['size']) as (returned,chunks):
                    async for chunk in chunks:
                        result.update(chunk)
                require(returned.size==member['size'] and result.digest()==expected,'member_digest')
                exported+=1
                found=True
                break
            if found:
                break
    require(previews and exported>=2,'media_coverage')
    report['results']['RD08']=dict(passed=True,previews=previews,exported=exported,http=dict(stats),
                                     seconds=round(time.monotonic()-start,3))
    report['active']='RD09'
    start=time.monotonic()
    stats.clear()
    page=await browser.search(owner,thread,ReferenceQuery(query='',limit=2))
    require(page['next_cursor'],'cursor_missing')
    try:
        await browser.search(owner,'another',ReferenceQuery(query='',limit=2,cursor=page['next_cursor']))
    except ReferenceUnavailable as exc:
        require(exc.args==('reference_cursor_stale',),'wrong_cursor_error')
    else:
        raise AssertionError('cursor_escaped')
    settings.reference_switch_file.write_text('off')
    require((await probe.get('/ready')).status_code==503,'switch_not_closed')
    try:
        await browser.search(owner,thread,ReferenceQuery(query=''))
    except ReferenceUnavailable as exc:
        require(exc.args==('reference_disabled',),'disabled_error')
    else:
        raise AssertionError('switch_ignored')
    settings.reference_switch_file.write_text('on')
    require((await probe.get('/ready')).status_code==200,'switch_not_open')
    report['results']['RD09']=dict(passed=True,http=dict(stats),seconds=round(time.monotonic()-start,3))
    report['active']='RD10'
    stats.clear()
    start=time.monotonic()
    for source in ['web','bilibili','bilibili_opus','moegirl','bwiki','images']:
        request=ResearchRequest(source=source,query='cloud',request_id=uuid.uuid4().hex,
                 owner_id=owner,thread_id=thread,job_id=uuid.uuid4().hex,generation=1)
        try:
            await worker.research(request)
        except ReferenceUnavailable as exc:
            require(exc.args==('reference_source_not_connected',),'wrong_source_error')
        else:
            raise AssertionError('source_access')
    require(stats=={424:6},'wrong_missing_response')
    nonces=[await cache.ttl(k) async for k in cache.scan_iter(match='vela:reference:task-nonce:*')]
    require(nonces and min(nonces)>0,'nonce_expiry')
    report['results']['RD10']=dict(passed=True,http=dict(stats),seconds=round(time.monotonic()-start,3),
        nonces_total=len(nonces),min_ttl=min(nonces),max_ttl=max(nonces),external_calls=False)


async def run(folder,dsn,redis,report):
    batches=samples(folder)
    db=await asyncpg.connect(dsn)
    cache=Redis.from_url(redis)
    try:
        await migrate(db)
        for meta,items in batches:
            await Catalog(db).activate(meta['sha256'],meta['revision'],meta['scope'],items,permit=lambda:True)
        switch=folder/'enabled'
        switch.write_text('on')
        settings=ServiceSettings(reference_enabled=True,reference_switch_file=switch,reference_owners='sample',
            reference_object_root=folder/'objects',reference_database_url=dsn,reference_nonce_redis_url=redis,
            reference_web_key=None,reference_bili_key=None,reference_bili_secret=None,reference_bili_source='',
            reference_search_limit=1,reference_search_backends='web,bilibili')
        keys={name:uuid.uuid4().hex for name in ['api','gateway','job-worker']}
        clients=[ReferenceClient(settings,name,key) for name,key in keys.items()]
        await exercise(folder,db,cache,create_app(settings,keys=keys),settings,clients,report)
    finally:
        await db.close()
        await cache.aclose()


def main(output):
    report=dict(active='setup',passed=False,results={},cleanup=False)
    try:
        with tempfile.TemporaryDirectory(dir=ROOT/'.data') as tmp,disposable_postgres() as (_,dsn):
            folder=Path(tmp)
            path=folder/'redis.sock'
            proc=subprocess.Popen(['redis-server','--port','0','--unixsocket',str(path),
                '--save','','--appendonly','no','--dir',tmp],stdout=subprocess.DEVNULL)
            try:
                for _ in range(60):
                    if path.is_socket():
                        break
                    time.sleep(.05)
                require(path.is_socket(),'redis_start')
                asyncio.run(run(folder,dsn('rd').replace('+asyncpg',''),'unix://'+str(path),report))
            finally:
                proc.terminate()
                proc.wait(10)
        report.update(active='complete',passed=True,cleanup=True)
    except Exception as exc:
        report['error']=str(exc) if isinstance(exc,AssertionError) and str(exc).isidentifier() else type(exc).__name__
        import traceback
        report['location']=[(Path(e.filename).name,e.lineno) for e in traceback.extract_tb(exc.__traceback__)[-5:]]
    output.write_text(json.dumps(report,indent=2)+'\n')
    print(report['active'],report.get('error','ok'),flush=True)
    return report['passed']


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--report',type=Path,required=True)
    raise SystemExit(not main(parser.parse_args().report))
