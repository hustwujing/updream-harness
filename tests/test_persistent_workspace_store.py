import asyncio

import pytest
from types import SimpleNamespace

from test_persistent_workspace import policy
from sandbox_harness.common.catalog.catalog import HarnessCatalog
from sandbox_harness.common.contracts.domain import Harness,ThreadCreate
from sandbox_harness.common.db.core import CoreRepository


async def repository(tmp_path):
    value=CoreRepository('sqlite+aiosqlite:///'+str(tmp_path/'core.db'),namespace='test')
    await value.initialize();return value


async def test_concurrent_registration_and_access_ensure_one_binding_and_operation(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path)
    try:
        rows=await asyncio.gather(*(store.ensure_persistent_workspace('a'*64,value,
            authenticated=True) for _ in range(20)))
        assert len({row['id'] for row in rows})==1
        binding=await store.get_persistent_workspace(rows[0]['id'])
        assert binding['state']=='PROVISIONING' and binding['generation']==1
        assert binding['provider']=='aliyun-agenticfs'
        assert binding['authority_id']==value.authority_id
        operations=await store.list_persistent_workspace_operations(binding['id'])
        assert len(operations)==1 and operations[0]['kind']=='provision'
        assert operations[0]['state']=='PENDING' and operations[0]['phase']=='START'
    finally:await store.close()


async def test_anonymous_or_disabled_policy_does_not_create_binding(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path)
    try:
        assert await store.ensure_persistent_workspace('a'*64,value,authenticated=False) is None
        assert await store.ensure_persistent_workspace('a'*64,
            value.model_copy(update={'enabled':False}),authenticated=True) is None
        assert await store.list_persistent_workspace_operations()==[]
    finally:await store.close()


async def test_claim_advance_and_complete_projects_frozen_mount(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path)
    try:
        binding=await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        claimed=await store.claim_persistent_workspace_operations('worker',limit=4,lease_seconds=30)
        assert len(claimed)==1 and claimed[0]['claim_generation']==1
        operation=claimed[0]
        updated=await store.advance_persistent_workspace_operation(operation['id'],'worker',1,
            expected_phase='START',next_phase='RESOURCE_READY',
            external_state={'resource_id':'external-1'})
        assert updated['phase']=='RESOURCE_READY'
        completed=await store.complete_persistent_workspace_provision(operation['id'],'worker',1,
            mount_ref='provider-mount-ref',external_state={'resource_id':'external-1'})
        assert completed['state']=='READY'
        mount=await store.persistent_workspace_mount('a'*64,value)
        assert mount and mount.binding_id==binding['id'] and mount.generation==1
        assert mount.provider=='aliyun-agenticfs' and mount.mount_ref=='provider-mount-ref'
        assert mount.policy_digest==value.digest()
        assert await store.claim_persistent_workspace_operations('other',limit=4,
            lease_seconds=30)==[]
    finally:await store.close()


async def test_stale_operation_claim_cannot_advance_or_complete(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path)
    try:
        await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        operation=(await store.claim_persistent_workspace_operations('worker',limit=1,
            lease_seconds=30))[0]
        with pytest.raises(RuntimeError,match='stale_persistent_workspace_claim'):
            await store.advance_persistent_workspace_operation(operation['id'],'other',1,
                expected_phase='START',next_phase='RESOURCE_READY',external_state={})
        with pytest.raises(RuntimeError,match='stale_persistent_workspace_claim'):
            await store.complete_persistent_workspace_provision(operation['id'],'worker',2,
                mount_ref='provider-mount-ref',external_state={})
    finally:await store.close()


async def test_retry_wait_is_bounded_and_not_immediately_reclaimed(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path)
    try:
        await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        operation=(await store.claim_persistent_workspace_operations('worker',limit=1,
            lease_seconds=30))[0]
        deferred=await store.defer_persistent_workspace_operation(operation['id'],'worker',1,
            error_code='persistent_workspace_reconciliation_pending',retry_seconds=30)
        assert deferred['state']=='RETRY_WAIT' and deferred['attempts']==1
        assert await store.claim_persistent_workspace_operations('worker',limit=1,
            lease_seconds=30)==[]
        binding=await store.get_persistent_workspace(operation['binding_id'])
        assert binding['state']=='PROVISIONING'
        assert await store.persistent_workspace_mount('a'*64,value) is None
    finally:await store.close()


async def test_policy_change_never_silently_reuses_ready_binding(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path)
    try:
        await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        operation=(await store.claim_persistent_workspace_operations('worker',limit=1,
            lease_seconds=30))[0]
        await store.complete_persistent_workspace_provision(operation['id'],'worker',1,
            mount_ref='provider-mount-ref',external_state={})
        changed=value.model_copy(update={'mount_dir':'/mnt/other'})
        assert await store.persistent_workspace_mount('a'*64,changed) is None
        with pytest.raises(RuntimeError,match='persistent_workspace_policy_conflict'):
            await store.ensure_persistent_workspace('a'*64,changed,authenticated=True)
    finally:await store.close()


async def test_quota_request_marks_degraded_even_when_expansion_is_disabled(tmp_path):
    store=await repository(tmp_path);base=policy(tmp_path)
    value=base.model_copy(update={'quota':base.quota.model_copy(update={'auto_expand':False})})
    try:
        binding=await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        operation=(await store.claim_persistent_workspace_operations('worker',limit=1,
            lease_seconds=30))[0]
        await store.complete_persistent_workspace_provision(operation['id'],'worker',1,
            mount_ref='provider-mount-ref',external_state={})
        assert await store.request_persistent_workspace_expand('a'*64,value) is None
        current=await store.get_persistent_workspace(binding['id'])
        assert current['state']=='DEGRADED_QUOTA'
        assert current['error_code']=='persistent_workspace_quota_exceeded'
    finally:await store.close()


async def test_committed_thread_delete_enqueues_gc_without_blocking_core_delete(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path);owner='a'*64
    try:
        binding=await store.ensure_persistent_workspace(owner,value,authenticated=True)
        operation=(await store.claim_persistent_workspace_operations('worker',limit=1,
            lease_seconds=30))[0]
        await store.complete_persistent_workspace_provision(operation['id'],'worker',1,
            mount_ref='provider-mount-ref',external_state={})
        profile=HarnessCatalog().resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level='standard',title='delete'),profile,owner)
        async with store.transaction() as db:
            await store._apply_thread_lifecycle(db,SimpleNamespace(
                owner_id=owner,thread_id=thread.id,action='delete'))
        assert await store.get_thread(thread.id) is None
        operations=await store.list_persistent_workspace_operations(binding['id'])
        gc=next(row for row in operations if row['kind']=='gc')
        assert gc['state']=='PENDING' and gc['request']['thread_id']==thread.id
    finally:await store.close()


@pytest.mark.parametrize("outcome",["completed","failed","retry"])
async def test_delete_during_expand_cannot_be_undone_by_late_receipt(tmp_path,outcome):
    store=await repository(tmp_path)
    value=policy(tmp_path)
    try:
        binding=await store.ensure_persistent_workspace("a"*64,value,authenticated=True)
        async def claim():
            rows=await store.claim_persistent_workspace_operations("worker",limit=1,lease_seconds=30)
            return rows[0]["id"],"worker",rows[0]["claim_generation"]
        await store.complete_persistent_workspace_provision(*await claim(),
            mount_ref="synthetic",external_state={"resource":"fixture"})
        await store.request_persistent_workspace_expand("a"*64,value)
        expanding=await claim()
        deletion=await store.request_persistent_workspace_delete("a"*64,value)
        if outcome=="completed":
            await store.complete_persistent_workspace_expand(*expanding,external_state={"expanded":True})
        elif outcome=="failed":
            await store.fail_persistent_workspace_operation(*expanding,error_code="fixture_failure")
        else:
            await store.defer_persistent_workspace_operation(*expanding,error_code="fixture_pending",retry_seconds=300)
        current=await store.get_persistent_workspace(binding["id"])
        assert current["state"]=="DELETING"
        assert await store.persistent_workspace_mount("a"*64,value) is None
        commands=await store.list_persistent_workspace_operations(binding["id"])
        old=next(row for row in commands if row["kind"]=="expand")
        assert old["phase"]=="SUPERSEDED" and old["state"]=="COMPLETED"
        if outcome=="completed":
            assert current["external_state"]["expanded"]
        deleting=await claim()
        assert deleting[0]==deletion["id"]
        await store.complete_persistent_workspace_delete(*deleting,external_state={})
        assert (await store.get_persistent_workspace(binding["id"]))["state"]=="DELETED"
    finally:
        await store.close()
