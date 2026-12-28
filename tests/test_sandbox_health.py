import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from sandbox_harness.common.contracts.domain import Harness,now
from sandbox_harness.common.contracts.sandbox_contracts import SandboxCreateOutcomeUnknown
from sandbox_harness.common.db.models import JobRow,SandboxAllocationRow,SandboxAuditRow
from sandbox_harness.common.sandbox.pool import SandboxPool
from sandbox_harness.common.sandbox.sandbox import FakeSandboxBackend
from sandbox_harness.services.allocation_worker import allocation_dispatch as dispatch
from test_allocation_recovery import issued_allocation
from test_allocation_dispatch import fixture
from test_sandbox_ownership import setup_owned
from tools.sandbox_health import compare


async def test_absence_requires_fresh_observation_after_deadline(tmp_path,monkeypatch):
    clock=now()
    class Slow(FakeSandboxBackend):
        async def reconcile_create(self,*args):
            nonlocal clock
            clock+=timedelta(seconds=2)
            return None
    store,context,request=await fixture(tmp_path)
    backend=Slow()
    try:
        key,*_=await issued_allocation(store,context,request,backend)
        async with store.connections.begin() as db:
            row=await db.get(SandboxAllocationRow,key)
            row.issued_at=clock-timedelta(seconds=599)
        monkeypatch.setattr(dispatch,'now',lambda:clock)
        service=dispatch.AllocationService(store,backend)
        for state in ('UNKNOWN','ABSENT'):
            await service.reconcile_once()
            async with store.connections() as db:
                assert (await db.get(SandboxAllocationRow,key)).state==state
            clock+=timedelta(seconds=100)
    finally:await store.close()


async def test_audit_preserves_wrapped_timeout_after_observation(tmp_path):
    class Timeout(FakeSandboxBackend):
        async def create(self,request):
            raise SandboxCreateOutcomeUnknown('sensitive') from TimeoutError('private')
    store,context,request=await fixture(tmp_path)
    backend=Timeout()
    try:
        await dispatch.AllocationClient(store,backend).enqueue(context,request)
        service=dispatch.AllocationService(store,backend)
        await service.run_once()
        await service.reconcile_once()
        async with store.connections() as db:
            audit=await db.scalar(select(SandboxAuditRow))
            assert json.loads(audit.detail_json)['reason']=='allocation_timeout'
            assert 'private' not in audit.detail_json and 'sensitive' not in audit.detail_json
    finally:await store.close()


async def test_replacement_waits_without_issuing_when_overlap_disabled(tmp_path):
    store,context,request=await fixture(tmp_path)
    provider=FakeSandboxBackend()
    try:
        key,*_=await issued_allocation(store,context,request,provider)
        async with store.connections.begin() as db:
            job=await db.get(JobRow,context.job.id)
            job.generation+=1
            job.allocation_replacements=1
            old=await db.get(SandboxAllocationRow,key)
            db.add(SandboxAllocationRow(id='b'*64,namespace=old.namespace,provider=old.provider,
                allocation_id='replacement',job_id=job.id,job_generation=job.generation,
                state='PENDING',request_json=old.request_json,request_digest=old.request_digest,
                created_at=now(),updated_at=now()))
        worker=dispatch.AllocationService(store,provider,max_overlaps=0)
        assert await worker._claim_creates(1)==[]
        async with store.connections.begin() as db:
            assert (await db.get(SandboxAllocationRow,'b'*64)).issued_at is None
            (await db.get(SandboxAllocationRow,key)).state='ABSENT'
        assert len(await worker._claim_creates(1))==1
    finally:await store.close()


async def test_primary_short_ttl_renewal_and_adoption(tmp_path):
    core,ledger,backend,thread,_=await setup_owned(tmp_path)
    pool=SandboxPool(backend,{h:'image' for h in Harness},{h:0 for h in Harness},
        ownership=ledger,ttl_seconds=3600,provision_ttl_seconds=300)
    try:
        sandbox=await pool.acquire(thread_id=thread.id,turn_id='cold',harness=Harness.CODEX,
            ownership_owner_id='owner',environment={})
        row=await ledger.get(ledger.identity(backend.provider,'cold'))
        assert json.loads(row['request_json'])['ttl_seconds']==300
        assert row['state']=='LIVE' and sandbox.id in backend.renewed
        assert (sandbox.expires_at-now()).total_seconds()>3500
        await pool.adopt(sandbox,thread_id=thread.id,turn_id='cold',ownership_owner_id='owner')
        await pool.release(sandbox,keep_attached=False)
    finally:
        await pool.close()
        await core.close()


def test_inventory_checks_both_handle_and_allocation_without_returning_ids():
    def item(key,handle):
        return SimpleNamespace(handle=SimpleNamespace(allocation_id=key,sandbox_id=handle))
    row=dict(kind='primary',state='LIVE',allocation_id='original',handle='{"sandbox_id":"secret"}',
             uncertain=False,terminal_job=False)
    assert compare([row],[item('original','secret')])['missing_provider_handles']==0
    result=compare([row],[item('original','wrong'),item('original','other')])
    assert result['duplicate_allocations']==1 and result['unmatched_provider_objects']==2
    assert result['missing_provider_handles']==1 and 'secret' not in str(result)


async def test_primary_renewal_failure_retains_handle_for_cleanup(tmp_path,monkeypatch):
    core,ledger,backend,thread,_=await setup_owned(tmp_path)
    pool=SandboxPool(backend,{h:'image' for h in Harness},{h:0 for h in Harness},
        ownership=ledger,ttl_seconds=3600,provision_ttl_seconds=300)
    async def unavailable(*args,**kwargs):
        raise TimeoutError
    monkeypatch.setattr(backend,'renew',unavailable)
    try:
        with pytest.raises(TimeoutError):
            await pool.acquire(thread_id=thread.id,turn_id='cold',harness=Harness.CODEX,
                ownership_owner_id='owner',environment={})
        row=await ledger.get(ledger.identity(backend.provider,'cold'))
        assert row['state']=='DELETE_PENDING' and row['handle']['sandbox_id'] in backend.items
        assert len(await ledger.capacity_obligations())==1
    finally:
        await pool.close()
        await core.close()
