import asyncio
from pathlib import Path

import httpx
import pytest

from sandbox_harness.common.contracts.gpu_scheduler import (
    GPUDevice,GPUNodeInventory,GPUReservationRequest,GPUSchedulerPolicy)
from sandbox_harness.common.scheduling.gpu_client import GPUSchedulerClient
from sandbox_harness.services.gpu_scheduler.gpu_service import GPUServiceSettings,create_app
from sandbox_harness.services.gpu_scheduler.repository import GPURepository


def policy_file(tmp_path:Path)->Path:
    path=tmp_path/'gpu-policy.yaml';path.write_text('''
schema_version: 1
global:
  allocation_mode: exclusive
  strategy: best_fit
  lease_seconds: 120
  renew_seconds: 40
  node_ttl_seconds: 30
  inventory_refresh_seconds: 2
  safety_factor: 1.0
  max_utilization_percent: 95
  allowed_gpu_uuids: []
  reserved_gpu_count: 0
models:
  sam3:
    mode: on_demand
    max_replicas: 8
    gpus_per_replica: 1
    min_vram_mb: 1000
  qwen-image-layered:
    mode: on_demand
    max_replicas: 8
    gpus_per_replica: 1
    min_vram_mb: 2000
  audio-transcribe:
    mode: on_demand
    max_replicas: 16
    gpus_per_replica: 0
''')
    return path


def inventory()->GPUNodeInventory:
    return GPUNodeInventory(node_id='node',generation=1,devices=(
        GPUDevice(uuid='GPU-aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',index=0,name='GPU',
            memory_total_mb=24000,memory_free_mb=22000,utilization_percent=10),
        GPUDevice(uuid='GPU-bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',index=1,name='GPU',
            memory_total_mb=24000,memory_free_mb=18000,utilization_percent=20)))


def request(identity,model='sam3',generation=1):
    return GPUReservationRequest(idempotency_key='controlled-worker:'+identity+':'+str(generation),
        owner_service='controlled-worker',owner_id=identity,job_id=identity,
        job_generation=generation,model_key=model,child_profile_id=model,
        runtime_profile_id='host-controlled',harness='codex',image_digest='a'*64)


async def test_gpu_repository_atomically_excludes_devices_and_reuses_identity(tmp_path):
    repo=GPURepository('sqlite+aiosqlite:///'+str(tmp_path/'gpu.db'));await repo.initialize()
    policy,digest=GPUSchedulerPolicy.load(policy_file(tmp_path));await repo.register_node(inventory())
    try:
        first,second=await asyncio.gather(repo.reserve(request('a'*32),policy,digest),
            repo.reserve(request('b'*32),policy,digest))
        assert len(set(first.gpu_ids+second.gpu_ids))==2
        repeated=await repo.reserve(request('a'*32),policy,digest)
        assert repeated.id==first.id and repeated.gpu_ids==first.gpu_ids
        conflict=request('a'*32,model='qwen-image-layered')
        with pytest.raises(RuntimeError,match='gpu_reservation_conflict'):
            await repo.reserve(conflict,policy,digest)
        await repo.transition(first.id,first.node_id,first.node_generation,'released',120)
        third=await repo.reserve(request('c'*32),policy,digest)
        assert third.gpu_ids==first.gpu_ids
    finally:await repo.close()


async def test_gpu_schema_requires_identity_and_migrates_legacy_database(tmp_path):
    from sqlalchemy import inspect
    from sandbox_harness.services.gpu_scheduler.schema_migration import migrate_gpu_schema
    url='sqlite+aiosqlite:///'+str(tmp_path/'legacy-gpu.db')
    repo=GPURepository(url);await repo.initialize()
    async with repo.engine.begin() as connection:
        await connection.exec_driver_sql('DROP TABLE gpu_schema_identity')
        indexes=await connection.run_sync(lambda value:{row['name']:row
            for table in ('gpu_nodes','gpu_reservations')
            for row in inspect(value).get_indexes(table)})
        for name,row in indexes.items():
            if not name.startswith('idx_'):continue
            table='gpu_nodes' if name.startswith('idx_gpu_nodes_') else 'gpu_reservations'
            legacy='ix_'+name[4:]
            await connection.exec_driver_sql(f'DROP INDEX "{name}"')
            await connection.exec_driver_sql(f'CREATE '+('UNIQUE ' if row['unique'] else '')+
                f'INDEX "{legacy}" ON "{table}" ('+
                ','.join(f'"{column}"' for column in row['column_names'])+')')
        await connection.exec_driver_sql('CREATE INDEX "ix_gpu_reservations_idempotency_key" '
            'ON "gpu_reservations" ("idempotency_key")')
    await repo.close()
    stale=GPURepository(url)
    try:
        with pytest.raises(RuntimeError,match='gpu_database_unversioned'):
            await stale.initialize()
    finally:await stale.close()
    assert await migrate_gpu_schema(url)
    assert not await migrate_gpu_schema(url)
    current=GPURepository(url)
    try:await current.initialize()
    finally:await current.close()


async def test_gpu_scheduler_http_client_auth_capacity_and_lifecycle(tmp_path):
    repo=GPURepository('sqlite+aiosqlite:///'+str(tmp_path/'gpu.db'));await repo.initialize()
    await repo.register_node(GPUNodeInventory(node_id='node',generation=1,
        devices=(inventory().devices[0],)))
    settings=GPUServiceSettings(data_root=tmp_path,gpu_scheduler_token='x'*40,
        gpu_scheduler_policy_path=policy_file(tmp_path))
    app=create_app(settings,repo);transport=httpx.ASGITransport(app=app)
    client=GPUSchedulerClient('http://scheduler','x'*40,owner_service='controlled-worker',
        transport=transport,renew_seconds=.1)
    from sandbox_harness.common.scheduling.scheduler import ResourceRequest
    resource=ResourceRequest(child_profile_id='sam3',runtime_profile_id='host-controlled',
        harness='codex',image_digest='a'*64,gpu_count=1,gpu_memory_mb=1000)
    try:
        async with httpx.AsyncClient(transport=transport,base_url='http://scheduler') as raw:
            assert (await raw.get('/v1/inventory')).status_code==401
        reservation=await client.reserve('a'*32,1,resource)
        assert reservation.gpu_ids==('GPU-aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',)
        with pytest.raises(RuntimeError,match='no_compatible_node_capacity'):
            await client.reserve('b'*32,1,resource)
        running=await client.mark_running(reservation.id,reservation.node_id,
            reservation.node_generation)
        assert running.state=='running'
        assert await client.release(reservation.id,reservation.node_id,
            reservation.node_generation)
        assert await client.reservation_released(reservation.id,reservation.node_id,
            reservation.node_generation,job_id='a'*32,job_generation=1)
    finally:await repo.close()


async def test_expired_gpu_lease_waits_for_process_absence_before_reuse(tmp_path):
    from sqlalchemy import update
    from datetime import timedelta
    from sandbox_harness.services.gpu_scheduler.repository import GPUReservationRow,now
    repo=GPURepository('sqlite+aiosqlite:///'+str(tmp_path/'gpu.db'));await repo.initialize()
    policy,digest=GPUSchedulerPolicy.load(policy_file(tmp_path));await repo.register_node(
        GPUNodeInventory(node_id='node',generation=1,devices=(inventory().devices[0],)))
    try:
        first=await repo.reserve(request('a'*32),policy,digest)
        async with repo.connections.begin() as db:
            await db.execute(update(GPUReservationRow).where(GPUReservationRow.id==first.id)
                .values(expires_at=now()-timedelta(seconds=1)))
        assert await repo.reconcile_expired(set(first.gpu_ids))==[]
        with pytest.raises(RuntimeError,match='gpu_capacity_unavailable'):
            await repo.reserve(request('b'*32),policy,digest)
        assert await repo.reconcile_expired(set())==[first.id]
        second=await repo.reserve(request('b'*32),policy,digest)
        assert second.gpu_ids==first.gpu_ids
    finally:await repo.close()
