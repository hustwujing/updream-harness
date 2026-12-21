from __future__ import annotations

import json
import re
from datetime import timedelta

from sqlalchemy import and_,exists,or_,select
from sqlalchemy.orm import aliased

from sandbox_harness.common.contracts.domain import now
from sandbox_harness.common.contracts.persistent_workspace import (
    PersistentWorkspaceMount,PersistentWorkspacePolicy)
from .models import canonical_digest,canonical_json,utc_datetime
from .ownership_models import (
    PersistentWorkspaceBindingRow,PersistentWorkspaceOperationRow)


class PersistentWorkspaceTransactions:
    @staticmethod
    def _binding_view(row):
        if row is None:return None
        result={name:getattr(row,name) for name in (
            'id','namespace','owner_id','provider','authority_id','policy_digest',
            'mount_dir','mount_ref','state','generation','quota_bytes','quota_files',
            'used_bytes','used_files','observed_at','error_code','created_at','updated_at')}
        result['external_state']=json.loads(row.external_state_json or '{}')
        return result

    @staticmethod
    def _operation_view(row):
        result={name:getattr(row,name) for name in (
            'id','binding_id','binding_generation','kind','state','phase',
            'claim_owner','claim_generation','claim_expires_at','attempts',
            'next_attempt_at','error_code','created_at','updated_at')}
        result['external_state']=json.loads(row.external_state_json or '{}')
        result['request']=json.loads(row.request_json)
        return result

    def persistent_workspace_binding_id(self,owner_id:str,policy:PersistentWorkspacePolicy)->str:
        return canonical_digest([self.sandbox_namespace,'persistent-workspace',owner_id,
            policy.provider,policy.authority_id])

    async def ensure_persistent_workspace(self,owner_id:str,policy:PersistentWorkspacePolicy,
                                          *,authenticated:bool):
        if not authenticated or not policy.enabled:return None
        identity=self.persistent_workspace_binding_id(owner_id,policy)
        encoded=canonical_json(policy.model_dump(mode='json'));timestamp=now()
        operation_id=canonical_digest([identity,'provision',1])
        async with self.transaction() as db:
            await self.handoff._identity_lock(db,'persistent-workspace',identity)
            row=await db.get(PersistentWorkspaceBindingRow,identity,with_for_update=True)
            if row:
                if (row.owner_id!=owner_id or row.provider!=policy.provider
                        or row.authority_id!=policy.authority_id
                        or row.policy_digest!=policy.digest() or row.mount_dir!=policy.mount_dir):
                    raise RuntimeError('persistent_workspace_policy_conflict')
                return self._binding_view(row)
            row=PersistentWorkspaceBindingRow(id=identity,namespace=self.sandbox_namespace,
                owner_id=owner_id,provider=policy.provider,authority_id=policy.authority_id,
                policy_digest=policy.digest(),policy_json=encoded,mount_dir=policy.mount_dir,
                mount_ref='',external_state_json='{}',state='PROVISIONING',generation=1,
                quota_bytes=policy.quota.initial_bytes,quota_files=policy.quota.initial_files,
                used_bytes=0,used_files=0,created_at=timestamp,updated_at=timestamp)
            db.add(row)
            request=canonical_json({'binding_id':identity,'generation':1,
                'policy_digest':policy.digest(),'provider':policy.provider,
                'authority_id':policy.authority_id})
            db.add(PersistentWorkspaceOperationRow(id=operation_id,binding_id=identity,
                binding_generation=1,kind='provision',state='PENDING',phase='START',
                request_json=request,request_digest=canonical_digest(json.loads(request)),
                external_state_json='{}',created_at=timestamp,updated_at=timestamp))
            await db.flush()
            return self._binding_view(row)

    async def get_persistent_workspace(self,binding_id:str):
        async with self.connections() as db:
            row=await db.get(PersistentWorkspaceBindingRow,binding_id)
            return self._binding_view(row)

    async def list_persistent_workspace_operations(self,binding_id:str=''):
        async with self.connections() as db:
            query=select(PersistentWorkspaceOperationRow)
            if binding_id:query=query.where(PersistentWorkspaceOperationRow.binding_id==binding_id)
            rows=list((await db.scalars(query.order_by(
                PersistentWorkspaceOperationRow.created_at))).all())
            return [self._operation_view(row) for row in rows]

    async def claim_persistent_workspace_operations(self,owner:str,*,limit:int,
                                                     lease_seconds:int):
        if not owner or not 1<=limit<=100 or not 3<=lease_seconds<=300:
            raise ValueError('persistent_workspace_claim_invalid')
        timestamp=now()
        async with self.transaction() as db:
            expired=list((await db.scalars(select(PersistentWorkspaceOperationRow).where(
                PersistentWorkspaceOperationRow.state=='SENDING',
                PersistentWorkspaceOperationRow.claim_expires_at<=timestamp
            ).with_for_update(skip_locked=True))).all())
            for row in expired:
                row.state='RETRY_WAIT';row.claim_owner='';row.claim_expires_at=None
                row.next_attempt_at=timestamp;row.error_code=(
                    'persistent_workspace_reconciliation_pending');row.updated_at=timestamp
            prior=aliased(PersistentWorkspaceOperationRow)
            older=exists(select(prior.id).where(
                prior.binding_id==PersistentWorkspaceOperationRow.binding_id,
                prior.state.in_(['PENDING','RETRY_WAIT','SENDING']),
                or_(prior.created_at<PersistentWorkspaceOperationRow.created_at,
                    and_(prior.created_at==PersistentWorkspaceOperationRow.created_at,
                        prior.id<PersistentWorkspaceOperationRow.id))))
            rows=list((await db.scalars(select(PersistentWorkspaceOperationRow).where(
                PersistentWorkspaceOperationRow.state.in_(['PENDING','RETRY_WAIT']),
                or_(PersistentWorkspaceOperationRow.next_attempt_at.is_(None),
                    PersistentWorkspaceOperationRow.next_attempt_at<=timestamp),~older
            ).order_by(PersistentWorkspaceOperationRow.created_at).limit(limit)
                .with_for_update(skip_locked=True))).all())
            for row in rows:
                row.state='SENDING';row.claim_owner=owner
                row.claim_generation+=1
                row.claim_expires_at=timestamp+timedelta(seconds=lease_seconds)
                row.updated_at=timestamp
            return [self._operation_view(row) for row in rows]

    async def supersede_persistent_workspace_operation(self,operation_id,owner,generation,*,
            phase:str='SUPERSEDED',error_code:str='persistent_workspace_binding_superseded'):
        if phase not in {'SUPERSEDED','OBSOLETE'}:
            raise ValueError('persistent_workspace_supersede_phase_invalid')
        async with self.transaction() as db:
            row=await self._persistent_workspace_claim(db,operation_id,owner,generation)
            row.state='COMPLETED';row.phase=phase;row.error_code=error_code
            row.next_attempt_at=None;row.claim_owner='';row.claim_expires_at=None
            row.updated_at=now()
            return self._operation_view(row)

    async def _persistent_workspace_claim(self,db,operation_id,owner,generation):
        row=await db.get(PersistentWorkspaceOperationRow,operation_id,with_for_update=True)
        if (row is None or row.state!='SENDING' or row.claim_owner!=owner
                or row.claim_generation!=generation or row.claim_expires_at is None
                or utc_datetime(row.claim_expires_at)<=now()):
            raise RuntimeError('stale_persistent_workspace_claim')
        return row

    @staticmethod
    def _superseded_by_delete(row, binding, *, keep_receipt=False):
        # Called with the operation and binding locked in the same transaction.
        if binding is None or binding.generation != row.binding_generation:
            raise RuntimeError('persistent_workspace_generation_stale')
        if row.kind == 'delete' or binding.state not in {'DELETING', 'DELETED'}:
            return False
        row.state = 'COMPLETED'
        row.phase = 'SUPERSEDED' if binding.state == 'DELETING' else 'OBSOLETE'
        row.error_code = 'persistent_workspace_binding_superseded'
        row.claim_owner = ''
        row.claim_expires_at = row.next_attempt_at = None
        row.updated_at = now()
        if keep_receipt and binding.state == 'DELETING':
            # Deletion still needs identities returned by the last in-flight RPC.
            binding.external_state_json = row.external_state_json
            binding.updated_at = row.updated_at
        return True

    async def advance_persistent_workspace_operation(self,operation_id,owner,generation,*,
            expected_phase:str,next_phase:str,external_state:dict):
        if (not re.fullmatch(r'[A-Z][A-Z0-9_]{0,79}',expected_phase)
                or not re.fullmatch(r'[A-Z][A-Z0-9_]{0,79}',next_phase)):
            raise ValueError('persistent_workspace_phase_invalid')
        async with self.transaction() as db:
            row=await self._persistent_workspace_claim(db,operation_id,owner,generation)
            if row.phase!=expected_phase:
                raise RuntimeError('persistent_workspace_phase_conflict')
            current=json.loads(row.external_state_json or '{}');current.update(external_state)
            row.phase=next_phase;row.external_state_json=canonical_json(current);row.updated_at=now()
            binding=await db.get(PersistentWorkspaceBindingRow,row.binding_id,with_for_update=True)
            if not self._superseded_by_delete(row,binding,keep_receipt=True):
                binding.external_state_json=row.external_state_json;binding.updated_at=now()
            return self._operation_view(row)

    async def complete_persistent_workspace_provision(self,operation_id,owner,generation,*,
            mount_ref:str,external_state:dict):
        if not isinstance(mount_ref,str) or not 1<=len(mount_ref)<=256:
            raise ValueError('persistent_workspace_mount_ref_invalid')
        async with self.transaction() as db:
            row=await self._persistent_workspace_claim(db,operation_id,owner,generation)
            if row.kind!='provision':raise RuntimeError('persistent_workspace_operation_kind_invalid')
            current=json.loads(row.external_state_json or '{}');current.update(external_state)
            row.state='COMPLETED';row.phase='READY';row.external_state_json=canonical_json(current)
            row.claim_owner='';row.claim_expires_at=None;row.next_attempt_at=None
            row.error_code='';row.updated_at=now()
            binding=await db.get(PersistentWorkspaceBindingRow,row.binding_id,with_for_update=True)
            if self._superseded_by_delete(row,binding,keep_receipt=True):
                return self._binding_view(binding)
            if binding.state!='PROVISIONING':
                raise RuntimeError('persistent_workspace_binding_stale')
            binding.state='READY';binding.mount_ref=mount_ref
            binding.external_state_json=row.external_state_json;binding.error_code=''
            binding.updated_at=now()
            return self._binding_view(binding)

    async def defer_persistent_workspace_operation(self,operation_id,owner,generation,*,
            error_code:str,retry_seconds:int,count_attempt:bool=True):
        if (not re.fullmatch(r'[a-z][a-z0-9_]{1,79}',error_code)
                or not 1<=retry_seconds<=86400):
            raise ValueError('persistent_workspace_retry_invalid')
        async with self.transaction() as db:
            row=await self._persistent_workspace_claim(db,operation_id,owner,generation)
            row.state='RETRY_WAIT';row.attempts+=1 if count_attempt else 0;row.error_code=error_code
            row.next_attempt_at=now()+timedelta(seconds=retry_seconds)
            row.claim_owner='';row.claim_expires_at=None;row.updated_at=now()
            binding=await db.get(PersistentWorkspaceBindingRow,row.binding_id,with_for_update=True)
            if not self._superseded_by_delete(row,binding):
                binding.error_code=error_code;binding.updated_at=now()
            return self._operation_view(row)

    async def fail_persistent_workspace_operation(self,operation_id,owner,generation,*,
                                                  error_code:str):
        if not re.fullmatch(r'[a-z][a-z0-9_]{1,79}',error_code):
            raise ValueError('persistent_workspace_error_code_invalid')
        async with self.transaction() as db:
            row=await self._persistent_workspace_claim(db,operation_id,owner,generation)
            row.state='FAILED';row.attempts+=1;row.error_code=error_code
            row.next_attempt_at=None;row.claim_owner='';row.claim_expires_at=None
            row.updated_at=now()
            binding=await db.get(PersistentWorkspaceBindingRow,row.binding_id,with_for_update=True)
            if self._superseded_by_delete(row,binding):
                return self._operation_view(row)
            if row.kind!='delete':
                binding.state='DEGRADED_PROVIDER'
            binding.error_code=error_code
            binding.updated_at=now()
            return self._operation_view(row)

    async def request_persistent_workspace_expand(self,owner_id:str,
            policy:PersistentWorkspacePolicy):
        if not policy.enabled:return None
        identity=self.persistent_workspace_binding_id(owner_id,policy)
        async with self.transaction() as db:
            await self.handoff._identity_lock(db,'persistent-workspace-expand',identity)
            binding=await db.get(PersistentWorkspaceBindingRow,identity,with_for_update=True)
            if (binding is None or binding.policy_digest!=policy.digest()
                    or binding.state not in {'READY','DEGRADED_QUOTA'}):return None
            binding.state='DEGRADED_QUOTA';binding.error_code=(
                'persistent_workspace_quota_exceeded');binding.updated_at=now()
            if not policy.quota.auto_expand:return None
            target=min(policy.quota.maximum_bytes,max(
                int(binding.quota_bytes*policy.quota.expand_ratio),
                binding.quota_bytes+policy.quota.expand_min_bytes))
            if target<=binding.quota_bytes:return None
            request=canonical_json({'binding_id':binding.id,'generation':binding.generation,
                'target_bytes':target,'target_files':binding.quota_files})
            request_digest=canonical_digest(json.loads(request))
            operation_id=canonical_digest([binding.id,'expand',binding.generation,target])
            row=await db.get(PersistentWorkspaceOperationRow,operation_id,with_for_update=True)
            if row:return self._operation_view(row)
            timestamp=now();row=PersistentWorkspaceOperationRow(id=operation_id,
                binding_id=binding.id,binding_generation=binding.generation,kind='expand',
                state='PENDING',phase='START',request_json=request,request_digest=request_digest,
                external_state_json=binding.external_state_json,created_at=timestamp,
                updated_at=timestamp)
            db.add(row);binding.state='DEGRADED_QUOTA';binding.updated_at=timestamp
            await db.flush();return self._operation_view(row)

    async def complete_persistent_workspace_expand(self,operation_id,owner,generation,*,
            external_state:dict):
        async with self.transaction() as db:
            row=await self._persistent_workspace_claim(db,operation_id,owner,generation)
            if row.kind!='expand':raise RuntimeError('persistent_workspace_operation_kind_invalid')
            request=json.loads(row.request_json);current=json.loads(row.external_state_json or '{}')
            current.update(external_state);row.external_state_json=canonical_json(current)
            row.state='COMPLETED';row.phase='READY';row.claim_owner=''
            row.claim_expires_at=None;row.error_code='';row.updated_at=now()
            binding=await db.get(PersistentWorkspaceBindingRow,row.binding_id,with_for_update=True)
            if self._superseded_by_delete(row,binding,keep_receipt=True):
                return self._binding_view(binding)
            binding.quota_bytes=int(request['target_bytes']);binding.state='READY'
            binding.external_state_json=row.external_state_json;binding.error_code=''
            binding.updated_at=now();return self._binding_view(binding)

    async def enqueue_persistent_workspace_thread_gc_locked(self,db,owner_id:str,
                                                             thread_id:str)->int:
        rows=list((await db.scalars(select(PersistentWorkspaceBindingRow).where(
            PersistentWorkspaceBindingRow.namespace==self.sandbox_namespace,
            PersistentWorkspaceBindingRow.owner_id==owner_id,
            PersistentWorkspaceBindingRow.state.in_([
                'READY','DEGRADED_QUOTA','DEGRADED_PROVIDER']))
            .with_for_update())).all())
        created=0
        for binding in rows:
            request=canonical_json({'action':'delete_thread','thread_id':thread_id,
                'binding_id':binding.id,'generation':binding.generation})
            request_digest=canonical_digest(json.loads(request))
            operation_id=canonical_digest([binding.id,'gc',binding.generation,
                'delete_thread',thread_id])
            if await db.get(PersistentWorkspaceOperationRow,operation_id):continue
            timestamp=now();db.add(PersistentWorkspaceOperationRow(id=operation_id,
                binding_id=binding.id,binding_generation=binding.generation,kind='gc',
                state='PENDING',phase='START',request_json=request,
                request_digest=request_digest,external_state_json=binding.external_state_json,
                created_at=timestamp,updated_at=timestamp));created+=1
        return created

    async def complete_persistent_workspace_gc(self,operation_id,owner,generation,*,
                                               external_state:dict):
        async with self.transaction() as db:
            row=await self._persistent_workspace_claim(db,operation_id,owner,generation)
            if row.kind!='gc':raise RuntimeError('persistent_workspace_operation_kind_invalid')
            current=json.loads(row.external_state_json or '{}');current.update(external_state)
            row.external_state_json=canonical_json(current);row.state='COMPLETED';row.phase='READY'
            row.claim_owner='';row.claim_expires_at=None;row.error_code='';row.updated_at=now()
            binding=await db.get(PersistentWorkspaceBindingRow,row.binding_id,with_for_update=True)
            self._superseded_by_delete(row,binding)
            return self._operation_view(row)

    async def request_persistent_workspace_delete(self,owner_id:str,
            policy:PersistentWorkspacePolicy):
        identity=self.persistent_workspace_binding_id(owner_id,policy)
        async with self.transaction() as db:
            await self.handoff._identity_lock(db,'persistent-workspace-delete',identity)
            binding=await db.get(PersistentWorkspaceBindingRow,identity,with_for_update=True)
            if binding is None or binding.state=='DELETED':return None
            request=canonical_json({'action':'delete_binding','binding_id':binding.id,
                'generation':binding.generation})
            operation_id=canonical_digest([binding.id,'delete',binding.generation])
            row=await db.get(PersistentWorkspaceOperationRow,operation_id,with_for_update=True)
            if row:return self._operation_view(row)
            timestamp=now();row=PersistentWorkspaceOperationRow(id=operation_id,
                binding_id=binding.id,binding_generation=binding.generation,kind='delete',
                state='PENDING',phase='START',request_json=request,
                request_digest=canonical_digest(json.loads(request)),
                external_state_json=binding.external_state_json,created_at=timestamp,
                updated_at=timestamp)
            db.add(row);binding.state='DELETING';binding.updated_at=timestamp
            await db.flush();return self._operation_view(row)

    async def complete_persistent_workspace_delete(self,operation_id,owner,generation,*,
            external_state:dict):
        async with self.transaction() as db:
            row=await self._persistent_workspace_claim(db,operation_id,owner,generation)
            if row.kind!='delete':raise RuntimeError('persistent_workspace_operation_kind_invalid')
            row.state='COMPLETED';row.phase='DELETED';row.claim_owner=''
            row.claim_expires_at=None;row.error_code='';row.updated_at=now()
            binding=await db.get(PersistentWorkspaceBindingRow,row.binding_id,with_for_update=True)
            if binding is None or binding.generation!=row.binding_generation:
                raise RuntimeError('persistent_workspace_generation_stale')
            binding.state='DELETED';binding.mount_ref='';binding.error_code=''
            binding.external_state_json=canonical_json(external_state);binding.updated_at=now()
            return self._binding_view(binding)

    async def persistent_workspace_mount(self,owner_id:str,policy:PersistentWorkspacePolicy,*,
                                         include_degraded:bool=False):
        identity=self.persistent_workspace_binding_id(owner_id,policy)
        async with self.connections() as db:
            row=await db.get(PersistentWorkspaceBindingRow,identity)
            allowed={'READY','DEGRADED_QUOTA','DEGRADED_PROVIDER'} if include_degraded else {'READY'}
            if (row is None or row.state not in allowed or row.owner_id!=owner_id
                    or row.policy_digest!=policy.digest() or not row.mount_ref):return None
            return PersistentWorkspaceMount(provider=row.provider,binding_id=row.id,
                generation=row.generation,mount_ref=row.mount_ref,mount_dir=row.mount_dir,
                policy_digest=row.policy_digest)
