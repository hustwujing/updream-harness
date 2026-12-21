from test_persistent_workspace import policy
from test_persistent_workspace_store import repository

from sandbox_harness.common.contracts.persistent_workspace import (
    PersistentWorkspaceProviderPending,PersistentWorkspaceProviderResult)
from sandbox_harness.services.allocation_worker.persistent_workspace_service import (
    PersistentWorkspaceService)
from sandbox_harness.common.contracts.domain import now
from sandbox_harness.common.db.ownership_models import (
    PersistentWorkspaceOperationRow)


class Provider:
    provider='aliyun-agenticfs'
    def __init__(self,fail=False):self.calls=[];self.fail=fail
    async def advance(self,policy,binding,operation,checkpoint):
        self.calls.append((binding['id'],operation['phase']))
        if self.fail:
            raise PersistentWorkspaceProviderPending(
                'persistent_workspace_reconciliation_pending',30)
        operation=await checkpoint(operation['phase'],'RESOURCE_ACCEPTED',{
            'resource_id':'provider-resource'})
        return PersistentWorkspaceProviderResult('provider-mount',operation['external_state'])
    async def expand(self,policy,binding,operation,checkpoint):
        operation=await checkpoint(operation['phase'],'QUOTA_ACCEPTED',{
            **binding['external_state'],'expanded':True})
        return PersistentWorkspaceProviderResult(binding['mount_ref'],operation['external_state'])
    async def gc(self,policy,binding,operation,checkpoint):
        operation=await checkpoint(operation['phase'],'DELETE_ACCEPTED',{
            **binding['external_state'],'deleted_thread':operation['request']['thread_id']})
        return PersistentWorkspaceProviderResult(binding['mount_ref'],operation['external_state'])
    async def delete(self,policy,binding,operation,checkpoint):
        operation=await checkpoint(operation['phase'],'DELETE_ACCEPTED',{})
        return PersistentWorkspaceProviderResult('',operation['external_state'])
    async def aclose(self):pass


async def test_dispatcher_survives_claim_failure_and_full_concurrency(tmp_path,monkeypatch):
    import asyncio
    from types import SimpleNamespace
    value=policy(tmp_path);concurrency=value.provisioning.concurrency
    stop=asyncio.Event();entered=asyncio.Event();limits=[];calls=0
    async def claim(owner,*,limit,lease_seconds):
        nonlocal calls;calls+=1;limits.append(limit)
        assert limit>0
        if calls==1:raise ConnectionError('temporary')
        return [{'id':str(i)} for i in range(concurrency)]
    service=PersistentWorkspaceService(SimpleNamespace(claim_persistent_workspace_operations=claim),
        Provider(),value)
    async def execute(operation):
        entered.set();await stop.wait()
    monkeypatch.setattr(service,'_execute',execute)
    runner=asyncio.create_task(service.run(stop))
    try:
        await asyncio.wait_for(entered.wait(),2)
        await asyncio.sleep(.65)
        assert not runner.done() and calls==2
        assert limits==[concurrency,concurrency]
    finally:
        stop.set();await asyncio.wait_for(runner,2)


class PollingProvider(Provider):
    def __init__(self):super().__init__();self.polls=0
    async def advance(self,policy,binding,operation,checkpoint):
        self.polls+=1
        if self.polls<3:raise PersistentWorkspaceProviderPending(
            'persistent_workspace_provisioning',1)
        return await super().advance(policy,binding,operation,checkpoint)


async def test_generic_service_advances_provider_without_interpreting_resource_type(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path);provider=Provider()
    try:
        binding=await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        service=PersistentWorkspaceService(store,provider,value,owner='worker',lease_seconds=30)
        assert await service.run_once()==1
        current=await store.get_persistent_workspace(binding['id'])
        assert current['state']=='READY' and current['mount_ref']=='provider-mount'
        assert current['external_state']=={'resource_id':'provider-resource'}
        assert provider.calls==[(binding['id'],'START')]
    finally:await store.close()


async def test_generic_service_persists_provider_reconciliation_wait(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path);provider=Provider(fail=True)
    try:
        binding=await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        service=PersistentWorkspaceService(store,provider,value,owner='worker',lease_seconds=30)
        assert await service.run_once()==1
        operation=(await store.list_persistent_workspace_operations(binding['id']))[0]
        assert operation['state']=='RETRY_WAIT'
        assert operation['error_code']=='persistent_workspace_reconciliation_pending'
        assert await service.run_once()==0
    finally:await store.close()


async def test_normal_provider_poll_does_not_consume_failure_retry_budget(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path);provider=PollingProvider()
    try:
        binding=await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        service=PersistentWorkspaceService(store,provider,value,owner='worker',lease_seconds=30)
        await service.run_once();operation=(await store.list_persistent_workspace_operations(
            binding['id']))[0]
        assert operation['attempts']==0 and operation['state']=='RETRY_WAIT'
    finally:await store.close()


async def test_normal_provider_poll_is_info_not_warning(tmp_path,monkeypatch):
    store=await repository(tmp_path);value=policy(tmp_path);provider=PollingProvider();events=[]
    monkeypatch.setattr(
        'sandbox_harness.services.allocation_worker.persistent_workspace_service.event',
        lambda name,**fields:events.append((name,fields)))
    try:
        await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        service=PersistentWorkspaceService(store,provider,value,owner='worker',lease_seconds=30)
        await service.run_once()
        assert events==[('persistent_workspace.provision.deferred',{
            'level':20,'binding_id':events[0][1]['binding_id'],
            'operation_id':events[0][1]['operation_id'],'provider':'aliyun-agenticfs',
            'error_code':'persistent_workspace_provisioning','outcome':'deferred'})]
    finally:await store.close()


async def test_retry_exhaustion_degrades_binding_without_hot_loop(tmp_path):
    store=await repository(tmp_path);base=policy(tmp_path)
    value=base.model_copy(update={'provisioning':base.provisioning.model_copy(
        update={'retry_attempts':1})});provider=Provider(fail=True)
    try:
        binding=await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        service=PersistentWorkspaceService(store,provider,value,owner='worker',lease_seconds=30)
        assert await service.run_once()==1
        operation=(await store.list_persistent_workspace_operations(binding['id']))[0]
        current=await store.get_persistent_workspace(binding['id'])
        assert operation['state']=='FAILED' and current['state']=='DEGRADED_PROVIDER'
        assert await service.run_once()==0
    finally:await store.close()


async def test_configured_expand_operation_uses_same_generic_worker_lane(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path);provider=Provider()
    try:
        binding=await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        service=PersistentWorkspaceService(store,provider,value,owner='worker',lease_seconds=30)
        await service.run_once()
        operation=await store.request_persistent_workspace_expand('a'*64,value)
        assert operation and operation['request']['target_bytes']==20*1024**3
        await service.run_once()
        current=await store.get_persistent_workspace(binding['id'])
        assert current['state']=='READY' and current['quota_bytes']==20*1024**3
        assert current['external_state']['expanded'] is True
    finally:await store.close()


async def test_thread_gc_operation_is_async_and_uses_generic_worker_lane(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path);provider=Provider()
    try:
        binding=await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        service=PersistentWorkspaceService(store,provider,value,owner='worker',lease_seconds=30)
        await service.run_once()
        async with store.transaction() as db:
            assert await store.enqueue_persistent_workspace_thread_gc_locked(
                db,'a'*64,'t'*32)==1
        await service.run_once()
        operations=await store.list_persistent_workspace_operations(binding['id'])
        gc=next(row for row in operations if row['kind']=='gc')
        assert gc['state']=='COMPLETED'
        assert gc['external_state']['deleted_thread']=='t'*32
        assert (await store.get_persistent_workspace(binding['id']))['state']=='READY'
    finally:await store.close()


async def test_binding_delete_operation_uses_same_generic_worker_lane(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path);provider=Provider()
    try:
        binding=await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        service=PersistentWorkspaceService(store,provider,value,owner='worker',lease_seconds=30)
        await service.run_once()
        assert await store.request_persistent_workspace_delete('a'*64,value)
        await service.run_once()
        current=await store.get_persistent_workspace(binding['id'])
        assert current['state']=='DELETED' and current['mount_ref']==''
    finally:await store.close()


async def test_delete_intent_supersedes_waiting_provision_before_provider_reentry(tmp_path):
    store=await repository(tmp_path);value=policy(tmp_path);provider=Provider()
    try:
        binding=await store.ensure_persistent_workspace('a'*64,value,authenticated=True)
        operation=(await store.claim_persistent_workspace_operations(
            'first-worker',limit=1,lease_seconds=30))[0]
        await store.defer_persistent_workspace_operation(operation['id'],'first-worker',
            operation['claim_generation'],error_code='persistent_workspace_provisioning',
            retry_seconds=30,count_attempt=False)
        async with store.transaction() as db:
            row=await db.get(PersistentWorkspaceOperationRow,operation['id'],with_for_update=True)
            row.next_attempt_at=now()
        await store.request_persistent_workspace_delete('a'*64,value)
        service=PersistentWorkspaceService(store,provider,value,owner='worker',lease_seconds=30)
        assert await service.run_once()==1
        operations=await store.list_persistent_workspace_operations(binding['id'])
        provision=next(row for row in operations if row['kind']=='provision')
        delete=next(row for row in operations if row['kind']=='delete')
        assert provision['state']=='COMPLETED' and provision['phase']=='SUPERSEDED'
        assert delete['state']=='PENDING' and provider.calls==[]
        assert await service.run_once()==1
        current=await store.get_persistent_workspace(binding['id'])
        assert current['state']=='DELETED' and current['mount_ref']==''
    finally:await store.close()


async def test_delete_wins_at_provider_checkpoint_and_stops_further_calls(tmp_path):
    store=await repository(tmp_path)
    value=policy(tmp_path)
    class RacingProvider(Provider):
        async def expand(self,policy,binding,operation,checkpoint):
            await store.request_persistent_workspace_delete("a"*64,policy)
            await checkpoint(operation["phase"],"QUOTA_ACCEPTED",
                {**binding["external_state"],"late_id":"fixture"})
            self.calls.append("continued-after-delete")

        async def delete(self,policy,binding,operation,checkpoint):
            assert binding["external_state"]["late_id"]=="fixture"
            return await super().delete(policy,binding,operation,checkpoint)

    try:
        binding=await store.ensure_persistent_workspace("a"*64,value,authenticated=True)
        provider=RacingProvider()
        service=PersistentWorkspaceService(store,provider,value,owner="worker",lease_seconds=30)
        assert await service.run_once()==1
        await store.request_persistent_workspace_expand("a"*64,value)
        assert await service.run_once()==1
        assert "continued-after-delete" not in provider.calls
        assert (await store.get_persistent_workspace(binding["id"]))["state"]=="DELETING"
        assert await service.run_once()==1
        assert (await store.get_persistent_workspace(binding["id"]))["state"]=="DELETED"
    finally:
        await store.close()
