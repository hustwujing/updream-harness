from contextlib import AsyncExitStack
import asyncio
import importlib.util
import os
from pathlib import Path

import pytest
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.engine import URL

from sandbox_harness.common.db import domain_database as db
from sandbox_harness.common.db.media_repository import MediaRepository
from sandbox_harness.common.db.site_repository import SiteRepository
from sandbox_harness.services.gpu_scheduler.repository import GPURepository

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('database_capacity', ROOT/'deploy/ali/database_capacity.py')
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


@pytest.mark.parametrize('modern,expected', [(False,105),(True,84)])
def test_full_topology_and_projector_overlap(modern, expected):
    costs = {service:guard.budget(service, {}, modern) for service in guard.SERVICES}
    costs['api'] *= 2
    for service in ('platform-worker','job-worker','site-worker','media-worker','allocation-worker','sandbox-gateway'):
        costs[service] *= 2
    assert sum(costs.values()) == expected
    assert not guard.assess(costs,97,95,8)['allowed']
    assert guard.assess(costs,97,50,8)['allowed'] is modern
    costs['task-projector'] *= 2
    assert not guard.assess(costs,97,50,8)['allowed']


def test_pool_customization_cannot_expand_global_or_hide_processes():
    settings = {'SANDBOX_HARNESS_TASK_PROJECTION_PROCESSES':'5',
                'SANDBOX_HARNESS_DATABASE_POOL_SIZE':'3',
                'SANDBOX_HARNESS_DATABASE_MAX_OVERFLOW':'1',
                'SANDBOX_HARNESS_TASK_PROJECTION_READ_POOL_SIZE':'2',
                'SANDBOX_HARNESS_GPU_DATABASE_POOL_SIZE':'4'}
    assert guard.budget('task-projector',settings,True) == 5 * (4+2+2)
    assert guard.budget('gpu-scheduler',settings,True) == 3
    assert guard.budget('api',settings,True) == 16
    with pytest.raises(ValueError):
        guard.budget('task-projector',dict(settings,SANDBOX_HARNESS_TASK_PROJECTION_PROCESSES='0'),True)


def test_service_repository_pool_isolation(monkeypatch):
    for name in db.ConnectionPoolSettings.model_fields:
        monkeypatch.delenv('SANDBOX_HARNESS_'+name.upper(),raising=False)
    url = 'postgresql+asyncpg://localhost/unused'
    for cls in (MediaRepository, SiteRepository):
        assert cls(url,pool_service='task-projector').engine.pool.size() == 1
        assert cls(url).engine.pool.size() == 2
    assert GPURepository(url).engine.pool.size() == 2


@pytest.mark.skipif(not os.getenv('ENGINEERING_PG_SOCKET'), reason='use disposable PostgreSQL')
@pytest.mark.parametrize('service,domain,limit', [('task-projector','media',1),('gpu-scheduler','gpu',2)])
async def test_real_acquisition_timeout_and_recovery(monkeypatch,service,domain,limit):
    for name in db.ConnectionPoolSettings.model_fields:
        monkeypatch.delenv('SANDBOX_HARNESS_'+name.upper(),raising=False)
    monkeypatch.setenv('SANDBOX_HARNESS_DATABASE_POOL_TIMEOUT_SECONDS','.1')
    metrics = []
    monkeypatch.setattr(db,'business_metric',lambda name,value,**attrs:metrics.append((name,value,attrs)))
    url = URL.create('postgresql+asyncpg', username='postgres',database='postgres',
                     query={'host':os.environ['ENGINEERING_PG_SOCKET']}).render_as_string()
    engine = db.database_engine(url,domain,service)
    try:
        async with AsyncExitStack() as stack:
            for _ in range(limit):
                await stack.enter_async_context(engine.connect())
            with pytest.raises(PoolTimeout):
                async with engine.connect():
                    pytest.fail('unbudgeted overflow')
        async with engine.connect() as conn:
            assert (await conn.exec_driver_sql('SELECT 1')).scalar_one() == 1
        assert engine.pool.checkedout() == 0
        assert [v for name,v,_ in metrics if name.endswith('.timeout')] == [1]
        assert max(v for name,v,_ in metrics if name.endswith('.acquire')) >= 90
        assert max(v for name,v,_ in metrics if name.endswith('.utilization')) == 1
        assert all(attrs == {'domain':domain} for _,_,attrs in metrics)
        async def read():
            async with engine.connect() as conn:
                return (await conn.exec_driver_sql('SELECT 1')).scalar_one()
        assert await asyncio.gather(*(read() for _ in range(8))) == [1]*8
        monkeypatch.setattr(db,'business_metric',lambda *args,**kw:1/0)
        async with engine.connect() as conn:
            assert (await conn.exec_driver_sql('SELECT 1')).scalar_one() == 1
        assert engine.pool.checkedout() == 0
    finally:
        await engine.dispose()


def test_live_legacy_budget_persists_until_workers_reload(tmp_path,monkeypatch):
    monkeypatch.setattr(guard,'ROOT',tmp_path)
    current = tmp_path/'.data/service-current'
    current.mkdir(parents=True)
    for service in guard.SERVICES:
        (current/(service+'.json')).write_text('{"digest":"new"}')
    monkeypatch.setattr(guard,'modern_release',lambda service,digest:digest=='new')
    monkeypatch.setattr(guard,'running',lambda unit:None if unit in ('controlled-worker-1','gpu-scheduler-1','task-projector-1') else {guard.PREFIX+'RELEASE_DIGEST':'old'})
    env = {guard.PREFIX+'BACKEND':'aliyun'}
    assert sum(guard.inventory(env,[]).values()) == 105
    monkeypatch.setattr(guard,'running',lambda unit:None)
    assert sum(guard.inventory(env,[]).values()) == 84
    assert sum(guard.inventory(env,['task-projector']).values()) == 100
