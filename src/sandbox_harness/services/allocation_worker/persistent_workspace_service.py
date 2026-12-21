from __future__ import annotations

import asyncio
import uuid

from sandbox_harness.common.contracts.persistent_workspace import (
    PersistentWorkspacePolicy,PersistentWorkspaceProvider,
    PersistentWorkspaceProviderPending)
from sandbox_harness.common.observability.observability import (event)


class _Superseded(Exception):
    """Checkpoint committed a superseded receipt. No further provider RPC is legal."""


class PersistentWorkspaceService:
    def __init__(self,store,provider:PersistentWorkspaceProvider,
                 policy:PersistentWorkspacePolicy,*,owner:str='',lease_seconds:int=30):
        if provider.provider!=policy.provider:
            raise ValueError('persistent_workspace_provider_mismatch')
        self.store=store;self.provider=provider;self.policy=policy
        self.owner=owner or 'workspace-allocator-'+uuid.uuid4().hex
        self.lease_seconds=lease_seconds

    async def _execute(self,operation:dict)->None:
        binding=await self.store.get_persistent_workspace(operation['binding_id'])
        if (not binding or binding['provider']!=self.policy.provider
                or binding['policy_digest']!=self.policy.digest()):
            await self.store.defer_persistent_workspace_operation(operation['id'],self.owner,
                operation['claim_generation'],error_code='persistent_workspace_policy_conflict',
                retry_seconds=self.policy.provisioning.retry_max_seconds)
            return
        current=operation
        if binding['state'] in {'DELETING','DELETED'} and current['kind']!='delete':
            await self.store.supersede_persistent_workspace_operation(current['id'],self.owner,
                current['claim_generation'],phase=('OBSOLETE' if binding['state']=='DELETED'
                    else 'SUPERSEDED'),error_code='persistent_workspace_binding_superseded')
            event('persistent_workspace.operation.superseded',binding_id=binding['id'],
                operation_id=current['id'],provider=self.provider.provider,
                state_after=binding['state'],outcome='superseded')
            return

        async def defer(error_code:str,retry_seconds:int,*,count_attempt:bool=True):
            if count_attempt and current['attempts']+1>=self.policy.provisioning.retry_attempts:
                return await self.store.fail_persistent_workspace_operation(
                    current['id'],self.owner,current['claim_generation'],error_code=error_code)
            return await self.store.defer_persistent_workspace_operation(
                current['id'],self.owner,current['claim_generation'],error_code=error_code,
                retry_seconds=retry_seconds,count_attempt=count_attempt)

        async def checkpoint(expected_phase:str,next_phase:str,external_state:dict):
            nonlocal current
            current=await self.store.advance_persistent_workspace_operation(
                current['id'],self.owner,current['claim_generation'],
                expected_phase=expected_phase,next_phase=next_phase,
                external_state=external_state)
            if current['state']=='COMPLETED' and current['phase'] in {'SUPERSEDED','OBSOLETE'}:
                raise _Superseded
            return current

        try:
            if current['kind']=='provision':
                result=await self.provider.advance(self.policy,binding,current,checkpoint)
                settled=await self.store.complete_persistent_workspace_provision(current['id'],self.owner,
                    current['claim_generation'],mount_ref=result.mount_ref,
                    external_state=dict(result.external_state))
            elif current['kind']=='expand':
                result=await self.provider.expand(self.policy,binding,current,checkpoint)
                settled=await self.store.complete_persistent_workspace_expand(current['id'],self.owner,
                    current['claim_generation'],external_state=dict(result.external_state))
            elif current['kind']=='gc':
                result=await self.provider.gc(self.policy,binding,current,checkpoint)
                settled=await self.store.complete_persistent_workspace_gc(current['id'],self.owner,
                    current['claim_generation'],external_state=dict(result.external_state))
            elif current['kind']=='delete':
                result=await self.provider.delete(self.policy,binding,current,checkpoint)
                settled=await self.store.complete_persistent_workspace_delete(current['id'],self.owner,
                    current['claim_generation'],external_state=dict(result.external_state))
            else:raise RuntimeError('persistent_workspace_operation_kind_invalid')
            if current['kind']!='delete' and (settled.get('state') in {'DELETING','DELETED'}
                    or settled.get('phase') in {'SUPERSEDED','OBSOLETE'}):
                raise _Superseded
            event('persistent_workspace.provision.completed',binding_id=binding['id'],
                operation_id=current['id'],provider=self.provider.provider,outcome='success')
        except _Superseded:
            event('persistent_workspace.operation.superseded',binding_id=binding['id'],
                operation_id=current['id'],provider=self.provider.provider,outcome='superseded')
        except PersistentWorkspaceProviderPending as exc:
            await defer(exc.error_code,exc.retry_seconds,
                count_attempt=exc.error_code!='persistent_workspace_provisioning')
            expected_wait=exc.error_code in {
                'persistent_workspace_provisioning','persistent_workspace_cleanup_pending'}
            event('persistent_workspace.provision.deferred',level=20 if expected_wait else 30,
                binding_id=binding['id'],
                operation_id=current['id'],provider=self.provider.provider,
                error_code=exc.error_code,outcome='deferred')
        except asyncio.CancelledError:
            await asyncio.shield(self.store.defer_persistent_workspace_operation(
                current['id'],self.owner,current['claim_generation'],
                error_code='persistent_workspace_reconciliation_pending',
                retry_seconds=self.policy.provisioning.retry_initial_seconds,
                count_attempt=False))
            raise
        except Exception as exc:
            delay=min(self.policy.provisioning.retry_max_seconds,
                int(self.policy.provisioning.retry_initial_seconds*
                    self.policy.provisioning.retry_backoff_multiplier**min(current['attempts'],16)))
            await defer('persistent_workspace_provider_unavailable',max(1,delay))
            event('persistent_workspace.provision.failed',level=40,binding_id=binding['id'],
                operation_id=current['id'],provider=self.provider.provider,
                error_code='persistent_workspace_provider_unavailable',outcome='deferred',exc=exc)

    async def run_once(self,limit:int|None=None)->int:
        operations=await self.store.claim_persistent_workspace_operations(self.owner,
            limit=limit or self.policy.provisioning.concurrency,
            lease_seconds=self.lease_seconds)
        await asyncio.gather(*(self._execute(operation) for operation in operations))
        return len(operations)

    async def run(self,stop:asyncio.Event)->None:
        tasks=set();concurrency=self.policy.provisioning.concurrency
        try:
            while not stop.is_set():
                completed={task for task in tasks if task.done()};tasks-=completed
                for result in await asyncio.gather(*completed,return_exceptions=True):
                    if isinstance(result,Exception):
                        event('persistent_workspace.dispatch_failed',level=40,exc=result)
                available=concurrency-len(tasks)
                if available>0:
                    try:
                        operations=await self.store.claim_persistent_workspace_operations(
                            self.owner,limit=available,lease_seconds=self.lease_seconds)
                    except Exception as exc:
                        event('persistent_workspace.dispatch_failed',level=40,exc=exc)
                    else:
                        for operation in operations:
                            tasks.add(asyncio.create_task(self._execute(operation)))
                try:await asyncio.wait_for(stop.wait(),timeout=.5)
                except TimeoutError:pass
        finally:
            for task in tasks:task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
