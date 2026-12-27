"""Exercise real Redis on a private socket. No platform instance or TCP listener."""
import asyncio
from contextlib import contextmanager
from pathlib import Path
import shutil
import subprocess
import tempfile

import pytest

from sandbox_harness.common.execution.task_projection_cache import TaskProjectionCache,TaskProjectionCacheUnavailable


@contextmanager
def isolated_redis(sock):
    process=subprocess.Popen(['redis-server','--port','0','--unixsocket',str(sock),
        '--unixsocketperm','700','--dir',str(sock.parent),'--save','','--appendonly','no'],
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=5)


async def ready(sock,process):
    async with asyncio.timeout(4):
        while not sock.exists():
            assert process.poll() is None
            await asyncio.sleep(.01)


@pytest.mark.skipif(not shutil.which('redis-server'),reason='requires local redis-server')
async def test_projection_cache_concurrent_read_collision_and_disconnect():
    with tempfile.TemporaryDirectory(dir=Path('.data').resolve()) as folder:
        sock=Path(folder)/'r.sock'
        cache=TaskProjectionCache('unix://'+str(sock),'test:',policy_digest='policy',failure_threshold=1)
        try:
            with isolated_redis(sock) as process:
                await ready(sock,process)
                await cache.initialize()
                assert await cache.mark_pending('owner','task',1)
                assert (await cache.read('owner','task'))['state']=='pending'
                async def write(n,status='RUNNING'):
                    return await cache.write('owner','task',n,dict(status=status,number=n),ttl=60)
                assert await write(1)
                with pytest.raises(RuntimeError,match='generation_collision'):
                    await write(1,'FAILED')
                assert await cache.redis.hget(cache.status_key('owner','task'),'status')=='RUNNING'
                assert (await cache.read('owner','task',known_generation=1))['state']=='not_modified'
                assert await cache.read('other','task') is None
                async def writer():
                    for n in range(2,52):
                        assert await write(n)
                async def reader():
                    for _ in range(70):
                        data=await cache.read('owner','task')
                        assert data['generation']==data['body']['number']
                await asyncio.gather(writer(),reader(),reader())
                assert not await write(50)
                expected={'task':{'status':'RUNNING','generation':51,'updated_at':None}}
                assert await cache.read_statuses('owner',['task','missing'])==expected
                assert await cache.read_statuses('other',['task'])=={}
                await cache.redis.delete(cache.status_key('owner','task'))
                assert await cache.read_statuses('owner',['task'])==expected
                await cache.mark_queue_index_valid_if_empty(True)
                assert await cache.write('owner','task',52,
                    {'status':'QUEUED','queue':{'_index_key':'a','_index_score':1,'available':False}},ttl=60)
                assert (await cache.read('owner','task'))['body']['queue']['position']==1
            with pytest.raises(TaskProjectionCacheUnavailable,match='redis_unavailable'):
                await cache.read('owner','task')
            with pytest.raises(TaskProjectionCacheUnavailable,match='circuit_open'):
                await cache.read('owner','task')
            with isolated_redis(sock) as process:
                await ready(sock,process)
                cache._open_until=0
                assert await cache.read('owner','task') is None
                assert await write(53)
                assert (await cache.read('owner','task'))['generation']==53
        finally:
            await cache.close()
