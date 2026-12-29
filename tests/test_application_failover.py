"""SIGKILL only processes spawned by this test, with private stores and fake providers."""
import asyncio
import multiprocessing
import shutil
import signal
import tempfile
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select,update
from sandbox_harness.common.catalog.catalog import HarnessCatalog
from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.contracts.domain import Harness,ThreadCreate,TurnCreate,TurnState,now
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.db.models import JobLeaseRow,PlatformLeaderRow,SandboxAllocationRow,TurnRow
from sandbox_harness.common.events.events import RedisEventBus
from sandbox_harness.common.sandbox.sandbox import FakeSandboxBackend
from sandbox_harness.common.scheduling.node_agent import NodeRegistrar
from sandbox_harness.common.scheduling.scheduler import Scheduler
from sandbox_harness.services.api.sessions import LoginWindow
from sandbox_harness.services.allocation_worker.allocation_dispatch import AllocationClient,AllocationService
from sandbox_harness.services.sandbox_gateway.gateway import watch_streams
from test_allocation_dispatch import fixture
from test_gateway_security import claims
from test_job_worker import request,setup
from test_projection_faults import isolated_redis,ready
from test_scheduler import node
from test_support.legacy_store import Store


def child(pipe,kind,url,key):
    async def run():
        if kind=='api':
            window=LoginWindow(RedisEventBus(url,'test:'))
            for _ in range(5):assert await window.reserve(key)
        elif kind=='platform':
            store=CoreRepository(url,namespace='isolated')
            assert await store.claim_platform_leader('platform-coordinator','first',30)
            claim=await store.claim_turn(key,'first',30)
            await store.set_turn_state(key,TurnState.RUNNING,lease_owner='first',
                recovery_generation=claim.recovery_generation)
        elif kind=='job':
            store=Store(url)
            attempt=await store.claim_job(key,'first','node',30)
            await store.record_job_acceptance(key,'first',attempt.generation,
                external_execution_id='accepted-once',receipt={'accepted':True})
        elif kind=='allocation':
            store=Store(url)
            issued=await AllocationService(store,FakeSandboxBackend())._claim_creates(1)
            assert len(issued)==1 and issued[0]['id']==key
        elif kind=='projector':
            store=CoreRepository(url,namespace='isolated')
            assert len(await store.claim_internal_task_projections('first',limit=1,lease_seconds=10))==1
        elif kind=='site':
            store=Store(url)
            assert (await store.claim_site_jobs('first',1))[0]['id']==key
        elif kind=='media':
            from sandbox_harness.common.db.media_repository import MediaRepository
            store=MediaRepository(url)
            job=(await store.claim_media_jobs('first'))[0]
            await store.update_media_job(job['id'],'first',job['generation'],
                status='running',phase='provider_polling',provider_job_id='accepted-once')
        elif kind=='gpu':
            from test_gpu_scheduler import GPURepository,GPUSchedulerPolicy,request as gpu_request
            store=GPURepository(url)
            policy,digest=GPUSchedulerPolicy.load(Path(key))
            reservation=await store.reserve(gpu_request('a'*32),policy,digest)
            result=reservation.id
        elif kind=='task-client':
            from updream_task_client.app import resolve_visitor
            visitor,cookie=resolve_visitor(None,SimpleNamespace(task_client_cookie_signing_key='test-only'))
            result=(visitor,cookie)
        elif kind=='gateway':
            store=CoreRepository(url,namespace='isolated')
            class Response:
                async def aclose(self):
                    pipe.send('closed')
            watcher=asyncio.create_task(watch_streams(store,{key:{Response()}},{}))
        else:raise ValueError(kind)
        pipe.send('ready')
        if kind in {'gpu','task-client'}:pipe.send(result)
        await asyncio.Event().wait()
    asyncio.run(run())


@asynccontextmanager
async def worker(kind,url,key):
    context=multiprocessing.get_context('spawn')
    rx,tx=context.Pipe(duplex=False)
    process=context.Process(target=child,args=(tx,kind,url,key))
    process.start()
    tx.close()
    try:
        assert await asyncio.to_thread(rx.poll,15)
        assert rx.recv()=='ready'
        yield rx
    finally:
        if process.is_alive():process.kill()
        await asyncio.to_thread(process.join,5)
        rx.close()
        assert process.exitcode==-signal.SIGKILL
        process.close()


async def test_platform_sigkill_and_two_successors(tmp_path):
    url='sqlite+aiosqlite:///'+str(tmp_path/'core.db')
    core=CoreRepository(url,namespace='isolated')
    await core.initialize()
    try:
        profile=HarnessCatalog().resolve('codex','gpt-6','standard')
        thread=await core.create_thread(ThreadCreate(harness=Harness.CODEX,model='gpt-6'),profile,'owner')
        turn,_,_=await core.create_turn(thread.id,TurnCreate(message='fixture',idempotency_key='sigkill-turn'),profile,'owner')
        async with worker('platform',url,turn.id):
            assert not await core.claim_turn(turn.id,'other',30)
        assert not await core.claim_platform_leader('platform-coordinator','other',30)
        async with core.connections.begin() as db:
            await db.execute(update(TurnRow).values(lease_expires_at=now()-timedelta(seconds=1)))
            await db.execute(update(PlatformLeaderRow).values(expires_at=now()-timedelta(seconds=1)))
        claims=await asyncio.gather(*(core.claim_turn(turn.id,name,30) for name in ['second','third']))
        assert [r.recovery_generation for r in claims if r]==[2]
        assert not await core.renew_turn_lease(turn.id,'first',1,30)
        assert await core.claim_platform_leader('platform-coordinator','second',30)==2
    finally:await core.close()


async def test_job_sigkill_preserves_accepted_identity(tmp_path):
    store,_,job=await setup(tmp_path,request())
    try:
        async with worker('job',str(store.engine.url),job.id):pass
        async with store.connections.begin() as db:
            await db.execute(update(JobLeaseRow).values(expires_at=now()-timedelta(seconds=1)))
        assert not await store.renew_job_lease(job.id,'first',1,30)
        current=await store.claim_job(job.id,'second','node',30)
        assert current.generation==2
        assert (await store.latest_job_acceptance(job.id)).external_execution_id=='accepted-once'
        assert not await store.release_job_lease(job.id,'first',1)
    finally:await store.close()


async def test_allocation_sigkill_does_not_reissue_unknown(tmp_path):
    store,context,req=await fixture(tmp_path)
    provider=FakeSandboxBackend()
    try:
        key=await AllocationClient(store,provider).enqueue(context,req)
        async with worker('allocation',str(store.engine.url),key):pass
        async with store.connections.begin() as db:
            await db.execute(update(SandboxAllocationRow).values(claim_expires_at=now()-timedelta(seconds=1)))
        service=AllocationService(store,provider)
        await service.run_once()
        await service.reconcile_once()
        async with store.connections() as db:
            assert (await db.get(SandboxAllocationRow,key)).state=='UNKNOWN'
        assert not provider.items
    finally:await store.close()


async def test_gateway_peer_revocation_survives_sigkill(tmp_path):
    url='sqlite+aiosqlite:///'+str(tmp_path/'core.db')
    core=CoreRepository(url,namespace='isolated')
    await core.initialize()
    token=claims(Settings(_env_file=None),parent_nonce='parent',parent_token_budget=20)
    try:
        await core.authorize_capability(token)
        assert not await core.invalid_stream_capabilities({token.nonce})
        async with worker('gateway',url,token.nonce) as rx:
            await core.revoke_capability('parent',token.expires_at)
            assert await asyncio.to_thread(rx.poll,4)
            assert rx.recv()=='closed'
        with pytest.raises(ValueError,match='capability_revoked'):
            await core.authorize_capability(token)
    finally:await core.close()


@pytest.mark.skipif(not shutil.which('redis-server'),reason='private Redis fixture unavailable')
async def test_api_sigkill_does_not_reset_login_window():
    with tempfile.TemporaryDirectory(dir=Path('.data').resolve()) as folder:
        sock=Path(folder)/'r.sock'
        url='unix://'+str(sock)
        with isolated_redis(sock) as redis:
            await ready(sock,redis)
            bus=RedisEventBus(url,'test:')
            try:
                async with worker('api',url,'identity'):pass
                window=LoginWindow(bus)
                assert await window.reserve('identity') is None
                attempts=await asyncio.gather(*(window.reserve('another') for _ in range(10)))
                assert sum(bool(ticket) for ticket in attempts)==5
                await window.success('another',next(ticket for ticket in attempts if ticket))
                assert await window.reserve('another')
            finally:await bus.redis.aclose()


async def test_node_registrar_takeover_and_stale_inventory(tmp_path):
    url='sqlite+aiosqlite:///'+str(tmp_path/'node.db')
    store=CoreRepository(url,namespace='isolated')
    await store.initialize()
    scheduler=Scheduler(store)
    def new():
        agent=SimpleNamespace(node_id='node-a',generation=1,heartbeat_seconds=1,
            scheduler=scheduler,inventory=lambda:node(generation=agent.generation))
        return NodeRegistrar(agent)
    one,two=new(),new()
    try:
        assert await one.heartbeat()
        assert not await two.heartbeat()
        stale=one.identity,one.owner,one.epoch
        assert await store.release_platform_leader(*stale)
        assert await two.heartbeat()
        assert two.node.generation>one.node.generation
        assert await scheduler.register_node(node(generation=50),registration=stale) is None
    finally:await store.close()


async def test_media_sigkill_preserves_provider_id(tmp_path):
    from sandbox_harness.common.db.media_repository import MediaRepository
    from test_media_repository import source_payload,MediaJobRow
    url='sqlite+aiosqlite:///'+str(tmp_path/'media.db')
    store=MediaRepository(url)
    await store.initialize()
    try:
        task=await store.accept_source_job(source_payload())
        async with worker('media',url,task.id):pass
        async with store.connections.begin() as db:
            await db.execute(update(MediaJobRow).values(lease_expires_at=now()-timedelta(seconds=1)))
        claim=(await store.claim_media_jobs('second'))[0]
        assert claim['id']==task.id and claim['provider_job_id']=='accepted-once'
    finally:await store.close()


async def test_site_sigkill_reclaims_same_bundle(tmp_path):
    from test_site_durability_review12 import prepared,SiteDeployJobRow
    settings,store,_,_,_,draft,job=await prepared(tmp_path)
    try:
        async with worker('site',settings.database_url,job.id):pass
        async with store.connections.begin() as db:
            await db.execute(update(SiteDeployJobRow).values(lease_expires_at=now()-timedelta(seconds=1)))
        claim=(await store.claim_site_jobs('second',1))[0]
        assert claim['id']==job.id and claim['generation']==2 and claim['draft_id']==draft.id
    finally:await store.close()


async def test_projector_sigkill_preserves_dirty_generation(tmp_path):
    from sandbox_harness.common.db.models import TaskProjectionDirtyRow
    url='sqlite+aiosqlite:///'+str(tmp_path/'projector.db')
    core=CoreRepository(url,namespace='isolated')
    await core.initialize()
    try:
        profile=HarnessCatalog().resolve('codex','gpt-6','standard')
        task=await core.reserve_internal_task('user','app','test-projection','d'*64,profile,'fixture')
        async with worker('projector',url,task):pass
        async with core.connections.begin() as db:
            await db.execute(update(TaskProjectionDirtyRow).values(claim_expires_at=now()-timedelta(seconds=1)))
        claim=(await core.claim_internal_task_projections('second',limit=1,lease_seconds=10))[0]
        assert claim['task_id']==task
    finally:await core.close()


async def test_gpu_scheduler_sigkill_keeps_logical_reservation(tmp_path):
    from test_gpu_scheduler import GPURepository,GPUSchedulerPolicy,inventory,policy_file,request as gpu_request
    url='sqlite+aiosqlite:///'+str(tmp_path/'fake-gpu.db')
    store=GPURepository(url)
    await store.initialize()
    try:
        path=policy_file(tmp_path)
        policy,digest=GPUSchedulerPolicy.load(path)
        await store.register_node(inventory())
        async with worker('gpu',url,str(path)) as rx:identity=rx.recv()
        reservation=await store.reserve(gpu_request('a'*32),policy,digest)
        assert reservation.id==identity
    finally:await store.close()


async def test_task_client_sigkill_keeps_visitor_identity():
    from updream_task_client.app import resolve_visitor
    async with worker('task-client','','') as rx:
        visitor,cookie=rx.recv()
    assert resolve_visitor(cookie,SimpleNamespace(task_client_cookie_signing_key='test-only'))==(visitor,None)


async def test_peer_cleanup_unblocks_restored_job_capacity():
    from sandbox_harness.common.sandbox.pool import SandboxPool
    pool=SandboxPool(FakeSandboxBackend(),{h:'image' for h in Harness},{h:0 for h in Harness},max_sandboxes=1)
    async def absent():return []
    async def unavailable():raise TimeoutError
    try:
        await pool.restore_allocation_capacity([dict(provider='fake',allocation_id='old',profile_key='profile')])
        with pytest.raises(TimeoutError):await pool.reconcile_restored_capacity(unavailable)
        assert pool._user_slots.locked()
        await pool.reconcile_restored_capacity(absent)
        await pool.reconcile_restored_capacity(absent)
        assert pool._user_slots._value==1
    finally:await pool.close()


def test_standby_is_exclusive_and_takes_over_after_sigkill():
    import sys,subprocess,uuid,selectors
    key='test-standby-'+uuid.uuid4().hex
    code=("import sys,time;from deploy.ali.standby import acquire;"
          "guard=acquire(sys.argv[1]);print('ready',flush=True);time.sleep(30)")
    def spawn():
        return subprocess.Popen([sys.executable,'-B','-c',code,key],stdout=subprocess.PIPE)
    first=spawn()
    second=None
    try:
        with selectors.DefaultSelector() as poll:
            poll.register(first.stdout,selectors.EVENT_READ)
            assert poll.select(4) and first.stdout.readline()==b'ready\n'
            poll.unregister(first.stdout)
            second=spawn()
            poll.register(second.stdout,selectors.EVENT_READ)
            assert not poll.select(.5)
            first.kill()
            assert first.wait(timeout=3)==-signal.SIGKILL
            assert poll.select(3) and second.stdout.readline()==b'ready\n'
    finally:
        for process in (first,second):
            if process:
                if process.poll() is None:process.kill()
                process.wait(timeout=3)
                process.stdout.close()


async def test_simultaneous_platform_bootstrap_and_expired_reclaim():
    import os
    url=os.getenv('HA_TEST_POSTGRES_URL')
    if not url:pytest.skip('requires isolated PostgreSQL')
    stores=[CoreRepository(url,namespace='ha') for i in range(2)]
    await stores[0].initialize()
    try:
        claims=await asyncio.gather(*(s.claim_platform_leader('coordinator',str(i),30) for i,s in enumerate(stores)))
        assert sorted(n for n in claims if n)==[1]
        winner=claims.index(1)
        async with stores[0].connections.begin() as db:
            await db.execute(update(PlatformLeaderRow).where(PlatformLeaderRow.id=='coordinator').values(
                expires_at=now()-timedelta(seconds=1)))
        assert await stores[winner].claim_platform_leader('coordinator',str(winner),30)==2
        assert not await stores[winner].release_platform_leader('coordinator',str(winner),1)
    finally:
        for store in stores:await store.close()


def gateway_process(pipe,data,sock,index,ports,upstream=None):
    import socket
    import uvicorn
    import os
    from sandbox_harness.services.sandbox_gateway.gateway import create_gateway
    for name in list(os.environ):
        if name.startswith('SANDBOX_HARNESS_'):os.environ.pop(name)
    settings=Settings(_env_file=None,backend='fake',object_backend='local',data_root=data,
        database_url='sqlite+aiosqlite:///'+str(data/'gateway.db'),redis_url='unix://'+str(sock),
        gateway_bind_host='127.0.0.1',gateway_proxy_port=ports[1],gateway_bind_port=ports[0],
        service_instance_index=index,service_instance_count=2)
    if upstream:
        settings.upstream_codex=upstream
        os.environ['SANDBOX_HARNESS_UPSTREAM_CODEX_KEY']='test-only'
    app=create_gateway(settings)
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEPORT,1)
        listener.bind(('127.0.0.1',ports[0]))
        server=uvicorn.Server(uvicorn.Config(app,log_level='error',access_log=False))
        pipe.send('bound')
        server.run(sockets=[listener])


@pytest.mark.skipif(not shutil.which('redis-server'),reason='private Redis fixture unavailable')
async def test_two_gateway_listeners_survive_sigkill(tmp_path):
    import socket,httpx
    ctx=multiprocessing.get_context('spawn')
    with socket.socket() as a,socket.socket() as b:
        a.bind(('127.0.0.1',0));b.bind(('127.0.0.1',0))
        ports=a.getsockname()[1],b.getsockname()[1]
    with tempfile.TemporaryDirectory(dir=Path('.data').resolve()) as folder:
        sock=Path(folder)/'r.sock'
        with isolated_redis(sock) as redis:
            await ready(sock,redis)
            processes=[]
            async def probe(target):
                async with httpx.AsyncClient(trust_env=False,timeout=1,headers={'Connection':'close'}) as client:
                    for _ in range(60):
                        try:
                            result=await client.get(f'http://127.0.0.1:{ports[0]}/health')
                            if result.json()['instance']['index']==target and result.json()['ready']:return
                        except httpx.HTTPError:pass
                        await asyncio.sleep(.05)
                pytest.fail('gateway did not serve')
            try:
                for i in range(2):
                    rx,tx=ctx.Pipe(duplex=False)
                    proc=ctx.Process(target=gateway_process,args=(tx,tmp_path,sock,i,ports))
                    proc.start()
                    tx.close()
                    processes.append(proc)
                    assert await asyncio.to_thread(rx.poll,10) and rx.recv()=='bound'
                    rx.close()
                    await probe(i)
                processes[0].kill()
                await asyncio.to_thread(processes[0].join,4)
                assert processes[0].exitcode==-signal.SIGKILL
                await probe(1)
                _,writer=await asyncio.open_connection('127.0.0.1',ports[1])
                writer.close()
                await writer.wait_closed()
            finally:
                for proc in processes:
                    if proc.is_alive():proc.kill()
                    proc.join(3)
                    proc.close()


def test_projector_replicas_share_existing_global_process_budget():
    from sandbox_harness.services.task_projector.task_projector_service import assigned_indices
    groups=[set(assigned_indices(SimpleNamespace(service_instance_index=i,service_instance_count=2,
        task_projection_processes=5))) for i in (0,1)]
    assert not groups[0].intersection(groups[1])
    assert groups[0]|groups[1]==set(range(5))


@pytest.mark.skipif(not shutil.which('redis-server'),reason='private Redis fixture unavailable')
async def test_revoke_on_peer_closes_actual_sse_stream(tmp_path):
    import socket,httpx,time
    from sandbox_harness.common.security.capability import CapabilityCodec
    stopped=asyncio.Event()
    async def upstream(reader,writer):
        try:
            await reader.readuntil(b'\r\n\r\n')
            writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n')
            while True:
                writer.write(b'data: {"type":"response.output_text.delta","delta":"x"}\n\n')
                await writer.drain()
                await asyncio.sleep(.025)
        except (ConnectionError,asyncio.CancelledError):
            pass
        finally:
            writer.close()
            stopped.set()
    server=await asyncio.start_server(upstream,'127.0.0.1',0)
    backend='http://127.0.0.1:'+str(server.sockets[0].getsockname()[1])
    sockets=[socket.socket() for _ in range(4)]
    for s in sockets:s.bind(('127.0.0.1',0))
    ports=[s.getsockname()[1] for s in sockets]
    for s in sockets:s.close()
    ctx=multiprocessing.get_context('spawn')
    settings=Settings(_env_file=None,backend='fake')
    core=CoreRepository('sqlite+aiosqlite:///'+str(tmp_path/'gateway.db'),namespace=settings.namespace)
    await core.initialize()
    try:
        profile=HarnessCatalog().resolve('codex','gpt-5.6','standard')
        thread=await core.create_thread(ThreadCreate(harness=Harness.CODEX,model='gpt-5.6'),profile,'owner')
        turn,_,_=await core.create_turn(thread.id,TurnCreate(message='fixture',
            idempotency_key='gateway-revocation-test'),profile,'owner')
    finally:
        await core.close()
    token,claim=CapabilityCodec(settings.gateway_signing_key).issue(thread_id=thread.id,turn_id=turn.id,
        sandbox_id='fixture',harness=Harness.CODEX,model='gpt-5.6',routes=['/v1/models/codex'],
        ttl_seconds=60,max_requests=5,max_public_requests=1,token_budget=100000)
    with tempfile.TemporaryDirectory(dir=Path('.data').resolve()) as folder:
        sock=Path(folder)/'r.sock'
        with isolated_redis(sock) as cache:
            await ready(sock,cache)
            processes=[]
            try:
                async with httpx.AsyncClient(timeout=5,trust_env=False) as client:
                    addresses=[f'http://127.0.0.1:{p}' for p in ports[:2]]
                    for i,base in enumerate(addresses):
                        rx,tx=ctx.Pipe(duplex=False)
                        proc=ctx.Process(target=gateway_process,
                            args=(tx,tmp_path,sock,i,(ports[i],ports[i+2]),backend))
                        proc.start()
                        tx.close()
                        processes.append(proc)
                        assert await asyncio.to_thread(rx.poll,10) and rx.recv()=='bound'
                        rx.close()
                        for _ in range(60):
                            try:
                                if (await client.get(base+'/health')).json()['ready']:break
                            except httpx.HTTPError:pass
                            await asyncio.sleep(.05)
                        else:pytest.fail('test gateway not ready')
                    url=addresses[0]+'/v1/models/codex/responses'
                    args=dict(headers={'authorization':'Bearer '+token},json={'max_output_tokens':128,'stream':True})
                    async with client.stream('POST',url,**args) as response:
                        assert response.status_code==200
                        chunks=response.aiter_bytes()
                        assert await anext(chunks)
                        started=time.monotonic()
                        revoked=await client.post(addresses[1]+'/internal/revoke/'+claim.nonce,
                            headers={'x-sandbox-harness-control':settings.gateway_control_key})
                        assert revoked.status_code==200
                        async with asyncio.timeout(3):
                            try:
                                async for _ in chunks:pass
                            except httpx.RemoteProtocolError:pass
                        print('peer_stream_close_ms',round((time.monotonic()-started)*1000))
                        await asyncio.wait_for(stopped.wait(),2)
                    assert (await client.post(url,**args)).status_code==401
            finally:
                server.close()
                await server.wait_closed()
                for proc in processes:
                    if proc.is_alive():proc.kill()
                    proc.join(4)
                    proc.close()
