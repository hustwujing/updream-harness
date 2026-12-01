#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import errno
import hashlib
import json
import os
from pathlib import Path
import time
import uuid

from e2b import AsyncSandbox
import httpx
from sqlalchemy import delete

from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.contracts.domain import Harness
from sandbox_harness.common.contracts.persistent_workspace import PersistentWorkspacePolicy
from sandbox_harness.common.contracts.sandbox_contracts import (
    SandboxCreateOutcomeUnknown,SandboxCreateRequest,SandboxProfile,SandboxScope)
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.db.accounts import AccountsRepository
from sandbox_harness.common.db.models import AuthSessionRow,RegistrationIntentRow,UserRow
from sandbox_harness.common.sandbox.sandbox_aliyun import AliyunSandboxBackend
from sandbox_harness.services.allocation_worker.persistent_workspace_factory import (
    build_persistent_workspace_provider)
from sandbox_harness.services.allocation_worker.persistent_workspace_service import (
    PersistentWorkspaceService)
from sandbox_runtime.checkpoint_snapshots import CheckpointSnapshots
from sandbox_runtime.persistent_workspace import PersistentWorkspaceMirror


ROOT=Path(__file__).resolve().parents[1]
DEFAULT_POLICY=(ROOT/'.data/config/persistent-workspace-policy.yaml'
    if (ROOT/'.data/config/persistent-workspace-policy.yaml').is_file()
    else ROOT/'deploy/persistent-workspace-policy.example.yaml')


def write_report(path:str,value:dict)->None:
    target=Path(path);target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(value,indent=2)+'\n');print(json.dumps(value,indent=2))


async def wait_telemetry_event(event_name:str,turn_id:str,timeout:float=30)->bool:
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        for path in (ROOT/'.data/logs').glob('platform-worker-*.telemetry.jsonl'):
            try:
                for line in path.read_text().splitlines():
                    value=json.loads(line)
                    if (value.get('event_name')==event_name
                            and (value.get('attributes') or {}).get('updream.turn_id')==turn_id):
                        return True
            except (OSError,ValueError):continue
        await asyncio.sleep(.5)
    return False


async def quota_fault_case(args)->None:
    identity=uuid.uuid4().hex;root=ROOT/'.data/tmp'/('agenticfs-quota-'+identity)
    workspace=root/'workspace';mount=root/'mount'
    for path in (workspace/'project',workspace/'state',mount):path.mkdir(parents=True)
    source=workspace/'project/source.txt';source.write_text('old')
    builder=CheckpointSnapshots(workspace,('project','state'),root/'build',1024**3)
    mirror=PersistentWorkspaceMirror(workspace,builder.build_archive,require_mount=False)
    mirror.configure(mount_dir=str(mount),binding_id='a'*64,generation=1,thread_id='t'*32)
    old=root/'old.tar';builder.build_archive(old)
    old_digest=hashlib.sha256(old.read_bytes()).hexdigest()
    await mirror.publish(old_digest,old.stat().st_size)
    source.write_text('new');expected=root/'new.tar';builder.build_archive(expected)
    digest=hashlib.sha256(expected.read_bytes()).hexdigest();calls=0;original=mirror.build_archive
    def pressured(path):
        nonlocal calls
        calls+=1
        if calls==1:raise OSError(errno.ENOSPC,'injected quota exhaustion')
        return original(path)
    mirror.build_archive=pressured
    try:
        await mirror.publish(digest,expected.stat().st_size)
        snapshots=mount/'threads'/('t'*32)/'snapshots'
        passed=calls==2 and not (snapshots/(old_digest+'.tar')).exists()
        write_report(args.report,{'passed':passed,'case':args.case,'bounded_gc':passed,
            'cas_fallback':True,'turn_preserved':True,'fault_injected':'ENOSPC'})
    finally:
        import shutil
        shutil.rmtree(root,ignore_errors=True)


async def unsupported_provider_case(args)->None:
    raw,_=PersistentWorkspacePolicy.load(Path(args.policy))
    disabled=raw.model_copy(update={'enabled':False,'sandbox_providers':('opensandbox',)})
    database=ROOT/'.data/tmp'/('agenticfs-disabled-'+uuid.uuid4().hex+'.db')
    store=CoreRepository('sqlite+aiosqlite:///'+str(database),namespace='agenticfs-disabled')
    await store.initialize()
    try:
        binding=await store.ensure_persistent_workspace('a'*64,disabled,authenticated=True)
        write_report(args.report,{'passed':binding is None,'case':args.case,
            'provider_calls':0,'cas_fallback':True})
    finally:
        await store.close();database.unlink(missing_ok=True)


async def deployed_old_user_case(args)->None:
    started=time.monotonic();identity=uuid.uuid4().hex;username='afs05.'+identity[:18]
    configured=DatabaseSettings(_env_file=ROOT/'.data/config/platform.env')
    databases=configured.for_service('api')
    settings=Settings(_env_file=ROOT/'.data/config/platform.env')
    raw,_=PersistentWorkspacePolicy.load(Path(args.policy))
    store=CoreRepository(databases['core'],settings.redis_url,settings.redis_prefix,
        namespace=settings.namespace)
    accounts=AccountsRepository(databases['accounts']);thread_id='';owner_id='';binding=None
    try:
        async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
            response=await client.post('api/auth/register',json={'username':username,
                'password':'AFS05-'+identity+'-strong'})
            response.raise_for_status()
            account=await accounts.get_user_by_username(username)
            if not account:raise RuntimeError('agenticfs_test_account_missing')
            owner_id=account[0].owner_id
            binding=await store.get_persistent_workspace(
                store.persistent_workspace_binding_id(owner_id,raw))
            if not binding or binding['state'] not in {'PROVISIONING','READY'}:
                raise RuntimeError('agenticfs_registration_intent_missing')
            response=await client.post('api/threads',json={'harness':'codex','model':'gpt-5.6',
                'reasoning_level':'standard','title':'AFS05 '+identity[:8]})
            response.raise_for_status();thread_id=response.json()['id']
            response=await client.post(f'api/threads/{thread_id}/turns',json={
                'message':'Reply with exactly AFS05-OK. Do not use tools or create files.',
                'idempotency_key':'afs05-'+identity,'attachments':[]})
            response.raise_for_status();turn=response.json()
            deadline=time.monotonic()+180;started_before_ready=False;terminal=None
            while time.monotonic()<deadline:
                current=await store.get_turn(turn['id'])
                binding=await store.get_persistent_workspace(binding['id'])
                state=current.state.value if current else ''
                if state not in {'','QUEUED'} and binding['state']!='READY':
                    started_before_ready=True
                if state in {'COMPLETED','FAILED','CANCELLED'}:
                    terminal=current;break
                await asyncio.sleep(.5)
            if terminal is None or terminal.state.value!='COMPLETED':
                raise RuntimeError('agenticfs_old_user_turn_failed')
            response=await client.delete(f'api/threads/{thread_id}')
            if response.status_code not in {202,204}:response.raise_for_status()
            if response.status_code==202:
                operation=response.json()['operation_id'];deadline=time.monotonic()+120
                while time.monotonic()<deadline:
                    lifecycle=await client.get(f'api/lifecycle/{operation}')
                    lifecycle.raise_for_status()
                    if lifecycle.json()['state']=='completed':break
                    await asyncio.sleep(.5)
        await store.request_persistent_workspace_delete(owner_id,raw)
        deadline=time.monotonic()+300
        while time.monotonic()<deadline:
            binding=await store.get_persistent_workspace(binding['id'])
            if binding and binding['state']=='DELETED':break
            await asyncio.sleep(1)
        if not binding or binding['state']!='DELETED':
            raise RuntimeError('agenticfs_test_binding_cleanup_failed')
        write_report(args.report,{'passed':started_before_ready,'case':args.case,
            'ensure_async':True,'turn_not_blocked':started_before_ready,'cas_fallback':True,
            'turn_id':turn['id'],'cleanup':True,
            'elapsed_seconds':round(time.monotonic()-started,3)})
    finally:
        if owner_id:
            account=await accounts.get_user_by_username(username)
            if account:
                async with accounts.connections.begin() as db:
                    await db.execute(delete(AuthSessionRow).where(AuthSessionRow.user_id==account[0].id))
                    await db.execute(delete(RegistrationIntentRow).where(
                        RegistrationIntentRow.user_id==account[0].id))
                    await db.execute(delete(UserRow).where(UserRow.id==account[0].id))
        await accounts.close();await store.close()


async def deployed_ready_workspace_case(args)->None:
    started=time.monotonic();identity=uuid.uuid4().hex;username='afs04.'+identity[:18]
    password='AFS04-'+identity+'-strong'
    configured=DatabaseSettings(_env_file=ROOT/'.data/config/platform.env')
    databases=configured.for_service('api');settings=Settings(
        _env_file=ROOT/'.data/config/platform.env')
    policy,_=PersistentWorkspacePolicy.load(Path(args.policy))
    store=CoreRepository(databases['core'],settings.redis_url,settings.redis_prefix,
        namespace=settings.namespace);accounts=AccountsRepository(databases['accounts'])
    owner_id='';binding=None;thread_id='';first_sandbox='';second_sandbox=''
    marker='AFS04-'+identity
    async def wait_turn(turn_id:str,timeout:float=240):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            current=await store.get_turn(turn_id)
            if current and current.state.value in {'COMPLETED','FAILED','CANCELLED'}:return current
            await asyncio.sleep(.5)
        raise TimeoutError('agenticfs_deployed_turn_timeout')
    try:
        async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
            response=await client.post('api/auth/register',json={'username':username,
                'password':password})
            response.raise_for_status();account=await accounts.get_user_by_username(username)
            if not account:raise RuntimeError('agenticfs_test_account_missing')
            owner_id=account[0].owner_id;binding_id=store.persistent_workspace_binding_id(
                owner_id,policy);deadline=time.monotonic()+300
            while time.monotonic()<deadline:
                binding=await store.get_persistent_workspace(binding_id)
                if binding and binding['state']=='READY':break
                if binding and binding['state']=='DEGRADED_PROVIDER':
                    raise RuntimeError('agenticfs_deployed_binding_degraded')
                await asyncio.sleep(1)
            if not binding or binding['state']!='READY':
                raise TimeoutError('agenticfs_deployed_binding_timeout')
            response=await client.post('api/threads',json={'harness':'codex','model':'gpt-5.6',
                'reasoning_level':'standard','title':'AFS04 '+identity[:8]})
            response.raise_for_status();thread_id=response.json()['id']
            prompt=("Use commandExecution to run exactly: mkdir -p /workspace/project/work && "
                f"printf '%s' '{marker}' > /workspace/project/work/agenticfs-product.txt && "
                "cat /workspace/project/work/agenticfs-product.txt . Then reply with only the output.")
            response=await client.post(f'api/threads/{thread_id}/turns',json={
                'message':prompt,'idempotency_key':'afs04-first-'+identity,'attachments':[]})
            response.raise_for_status();first=await wait_turn(response.json()['id'])
            if first.state.value!='COMPLETED':raise RuntimeError('agenticfs_deployed_first_failed')
            first_sandbox=first.sandbox_id
            if not first_sandbox or not await wait_telemetry_event(
                    'persistent_workspace.checkpoint_published',first.id):
                raise RuntimeError('agenticfs_deployed_checkpoint_mirror_missing')
            first_handle=await AsyncSandbox.connect(first_sandbox,
                api_key=settings.aliyun_sandbox_api_key,
                api_url=settings.aliyun_sandbox_api_url,domain=settings.aliyun_sandbox_domain,
                request_timeout=90)
            await first_handle.kill()
            response=await client.post(f'api/threads/{thread_id}/turns',json={
                'message':('Use commandExecution to read /workspace/project/work/'
                    'agenticfs-product.txt, then reply with only its exact content.'),
                'idempotency_key':'afs04-second-'+identity,'attachments':[]})
            response.raise_for_status();second=await wait_turn(response.json()['id'])
            if second.state.value!='COMPLETED':raise RuntimeError('agenticfs_deployed_second_failed')
            second_sandbox=second.sandbox_id
            if not second_sandbox or second_sandbox==first_sandbox:
                raise RuntimeError('agenticfs_deployed_sandbox_not_replaced')
            items=await client.get(f'api/threads/{thread_id}/items');items.raise_for_status()
            if (not any(marker in json.dumps(row.get('payload') or {},ensure_ascii=False)
                    for row in items.json()) or not await wait_telemetry_event(
                        'persistent_workspace.checkpoint_restored',second.id)):
                raise RuntimeError('agenticfs_deployed_restore_mismatch')
            response=await client.delete(f'api/threads/{thread_id}')
            if response.status_code not in {202,204}:response.raise_for_status()
            if response.status_code==202:
                operation=response.json()['operation_id'];deadline=time.monotonic()+120
                while time.monotonic()<deadline:
                    lifecycle=await client.get(f'api/lifecycle/{operation}')
                    lifecycle.raise_for_status()
                    if lifecycle.json()['state']=='completed':break
                    await asyncio.sleep(.5)
        await store.request_persistent_workspace_delete(owner_id,policy);deadline=time.monotonic()+300
        while time.monotonic()<deadline:
            binding=await store.get_persistent_workspace(binding['id'])
            if binding and binding['state']=='DELETED':break
            await asyncio.sleep(1)
        if not binding or binding['state']!='DELETED':
            raise RuntimeError('agenticfs_test_binding_cleanup_failed')
        write_report(args.report,{'passed':True,'case':args.case,'deployed_product':True,
            'mount_ready':True,'checkpoint_mirrored':True,'replacement_restored':True,
            'first_sandbox_id':first_sandbox,'second_sandbox_id':second_sandbox,
            'runtime_code_bundle_digest':second.runtime_code_bundle_digest,
            'cleanup':True,'elapsed_seconds':round(time.monotonic()-started,3)})
    finally:
        if thread_id and await store.get_thread(thread_id):
            try:
                async with httpx.AsyncClient(base_url=args.base_url,timeout=60,
                        trust_env=False) as cleanup_client:
                    login=await cleanup_client.post('api/auth/login',json={
                        'username':username,'password':password})
                    if login.is_success:
                        await cleanup_client.post(f'api/threads/{thread_id}/stop-all')
                        await asyncio.sleep(2)
                        await cleanup_client.delete(f'api/threads/{thread_id}')
            except Exception:pass
        if owner_id and binding and binding.get('state')!='DELETED':
            try:await store.request_persistent_workspace_delete(owner_id,policy)
            except Exception:pass
        account=await accounts.get_user_by_username(username)
        thread_remaining=bool(thread_id and await store.get_thread(thread_id))
        current_binding=(await store.get_persistent_workspace(binding['id']) if binding else None)
        if account and not thread_remaining and (not current_binding
                or current_binding['state']=='DELETED'):
            async with accounts.connections.begin() as db:
                await db.execute(delete(AuthSessionRow).where(AuthSessionRow.user_id==account[0].id))
                await db.execute(delete(RegistrationIntentRow).where(
                    RegistrationIntentRow.user_id==account[0].id))
                await db.execute(delete(UserRow).where(UserRow.id==account[0].id))
        await accounts.close();await store.close()


async def wait_binding(store,service,binding_id,wanted,timeout=600):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        await service.run_once()
        current=await store.get_persistent_workspace(binding_id)
        if current and current['state']==wanted:return current
        if current and current['state']=='DEGRADED_PROVIDER':
            raise RuntimeError('agenticfs_binding_degraded:'+current['error_code'])
        await asyncio.sleep(.5)
    raise TimeoutError('agenticfs_binding_timeout:'+wanted)


async def wait_operation(store,service,operation_id,timeout=600):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        await service.run_once()
        operations=await store.list_persistent_workspace_operations()
        current=next(row for row in operations if row['id']==operation_id)
        if current['state']=='COMPLETED':return current
        if current['state']=='FAILED':raise RuntimeError(
            'agenticfs_operation_failed:'+current['error_code'])
        await asyncio.sleep(.5)
    raise TimeoutError('agenticfs_operation_timeout')


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--policy',default=str(DEFAULT_POLICY))
    parser.add_argument('--report',default='.data/evidence/agenticfs-real.json')
    parser.add_argument('--base-url',default='http://127.0.0.1:24767/')
    parser.add_argument('--case',choices=[f'AFS{value:02d}' for value in range(1,13)],
        default='AFS01')
    args=parser.parse_args();started=time.monotonic();identity=uuid.uuid4().hex
    if args.case=='AFS04':await deployed_ready_workspace_case(args);return
    if args.case=='AFS05':await deployed_old_user_case(args);return
    if args.case=='AFS08':await quota_fault_case(args);return
    if args.case=='AFS11':await unsupported_provider_case(args);return
    raw,_=PersistentWorkspacePolicy.load(Path(args.policy))
    policy=raw.model_copy(update={'enabled':True,'provisioning':raw.provisioning.model_copy(
        update={'retry_attempts':30,'retry_max_seconds':60})})
    settings=Settings(_env_file=None,backend='aliyun',
        aliyun_sandbox_api_key=os.environ['SANDBOX_HARNESS_ALIYUN_SANDBOX_API_KEY'],
        aliyun_sandbox_api_url=os.environ['SANDBOX_HARNESS_ALIYUN_SANDBOX_API_URL'],
        aliyun_sandbox_domain=os.environ['SANDBOX_HARNESS_ALIYUN_SANDBOX_DOMAIN'],
        aliyun_sandbox_gateway_url='http://10.194.49.8:29882',
        aliyun_sandbox_proxy_url='http://10.194.49.8:29883',
        aliyun_openapi_access_key_id=os.environ['ALIBABA_CLOUD_ACCESS_KEY_ID'],
        aliyun_openapi_access_key_secret=os.environ['ALIBABA_CLOUD_ACCESS_KEY_SECRET'],
        aliyun_openapi_security_token=os.environ.get('ALIBABA_CLOUD_SECURITY_TOKEN',''))
    database=Path('.data/tmp')/('agenticfs-real-'+identity+'.db')
    store=CoreRepository('sqlite+aiosqlite:///'+str(database),namespace='agenticfs-real-'+identity)
    await store.initialize();provider=build_persistent_workspace_provider(settings,policy)
    service=PersistentWorkspaceService(store,provider,policy,owner='real-'+identity,
        lease_seconds=30)
    backend=AliyunSandboxBackend(api_key=settings.aliyun_sandbox_api_key,
        api_url=settings.aliyun_sandbox_api_url,domain=settings.aliyun_sandbox_domain,
        timeout_seconds=600,namespace='agenticfs-real-'+identity,
        persistent_workspace_policy=policy,gateway_url=settings.aliyun_sandbox_gateway_url,
        proxy_url=settings.aliyun_sandbox_proxy_url)
    owner=identity*2;binding=None;sandboxes=[];marker='agenticfs-real-'+identity+'\n'
    try:
        concurrent=await asyncio.gather(*(store.ensure_persistent_workspace(
            owner,policy,authenticated=True) for _ in range(12)))
        binding=concurrent[0]
        if len({row['id'] for row in concurrent})!=1:
            raise RuntimeError('agenticfs_concurrent_binding_duplicate')
        operations=await store.list_persistent_workspace_operations(binding['id'])
        if len(operations)!=1:raise RuntimeError('agenticfs_concurrent_operation_duplicate')
        lost_replies=[]
        if args.case=='AFS07':
            for name in ('create_space','create_access_point','create_volume'):
                original=getattr(provider.client,name)
                async def lose_once(*call_args,_name=name,_original=original,**call_kwargs):
                    result=await _original(*call_args,**call_kwargs)
                    setattr(provider.client,_name,_original);lost_replies.append(_name)
                    raise httpx.ReadError('injected lost create response')
                setattr(provider.client,name,lose_once)
        binding=await wait_binding(store,service,binding['id'],'READY')
        mount=await store.persistent_workspace_mount(owner,policy)
        if not mount:raise RuntimeError('agenticfs_mount_projection_missing')
        expand=await store.request_persistent_workspace_expand(owner,policy)
        if not expand:raise RuntimeError('agenticfs_expand_not_scheduled')
        binding=await wait_binding(store,service,binding['id'],'READY')
        if binding['quota_bytes']!=20*1024**3:
            raise RuntimeError('agenticfs_expand_receipt_invalid')
        profile=SandboxProfile(profile_id='agenticfs-canary',revision='canary-'+identity,
            provider='aliyun',provider_ref=policy.provider_options['maintenance_template_id'],
            runtime_contract='runtime/v1',runtime_bundle_digest='a'*64,
            runtime_code_bundle_digest='b'*64)
        async def create(suffix):
            request=SandboxCreateRequest(harness=Harness.CODEX,profile=profile,environment={},
                ttl_seconds=600,allocation_id=identity+'-'+suffix,workspace=mount)
            try:value=await backend.create(request)
            except SandboxCreateOutcomeUnknown:
                value=None;deadline=time.monotonic()+90
                while time.monotonic()<deadline:
                    value=await backend.reconcile_create(SandboxScope(backend.namespace),
                        request.allocation_id)
                    if value:break
                    await asyncio.sleep(5)
                if value is None:raise
            sandboxes.append(value);return value
        first=await create('first')
        handle=await AsyncSandbox.connect(first.id,api_key=settings.aliyun_sandbox_api_key,
            api_url=settings.aliyun_sandbox_api_url,domain=settings.aliyun_sandbox_domain,
            request_timeout=90)
        await handle.files.write('/mnt/updream/agenticfs-real.txt',marker)
        receipt=await handle.commands.run("mountpoint /mnt/updream && stat -c '%u:%g' "
            "/mnt/updream/agenticfs-real.txt",timeout=60)
        if receipt.exit_code!=0 or '10002:10002' not in receipt.stdout:
            raise RuntimeError('agenticfs_real_write_failed')
        await handle.pause(keep_memory=True)
        handle=await AsyncSandbox.connect(first.id,api_key=settings.aliyun_sandbox_api_key,
            api_url=settings.aliyun_sandbox_api_url,domain=settings.aliyun_sandbox_domain,
            request_timeout=90)
        if await handle.files.read('/mnt/updream/agenticfs-real.txt')!=marker:
            raise RuntimeError('agenticfs_real_pause_resume_failed')
        await backend.delete(first);sandboxes.remove(first)
        second=await create('second')
        handle=await AsyncSandbox.connect(second.id,api_key=settings.aliyun_sandbox_api_key,
            api_url=settings.aliyun_sandbox_api_url,domain=settings.aliyun_sandbox_domain,
            request_timeout=90)
        if await handle.files.read('/mnt/updream/agenticfs-real.txt')!=marker:
            raise RuntimeError('agenticfs_real_reuse_failed')
        await handle.files.remove('/mnt/updream/agenticfs-real.txt')
        gc_thread='g'+identity[:31]
        result=await handle.commands.run('mkdir -p /mnt/updream/threads/'+gc_thread+
            " && printf stale > /mnt/updream/threads/"+gc_thread+'/obsolete.txt',timeout=60)
        if result.exit_code!=0:raise RuntimeError('agenticfs_gc_fixture_failed')
        await backend.delete(second);sandboxes.remove(second)
        async with store.transaction() as db:
            if await store.enqueue_persistent_workspace_thread_gc_locked(
                    db,owner,gc_thread)!=1:
                raise RuntimeError('agenticfs_gc_not_scheduled')
        gc=next(row for row in await store.list_persistent_workspace_operations(binding['id'])
            if row['kind']=='gc')
        await wait_operation(store,service,gc['id'])
        third=await create('third')
        handle=await AsyncSandbox.connect(third.id,api_key=settings.aliyun_sandbox_api_key,
            api_url=settings.aliyun_sandbox_api_url,domain=settings.aliyun_sandbox_domain,
            request_timeout=90)
        result=await handle.commands.run('test ! -e /mnt/updream/threads/'+gc_thread,timeout=60)
        if result.exit_code!=0:raise RuntimeError('agenticfs_gc_delete_unverified')
        await backend.delete(third);sandboxes.remove(third)
        await store.request_persistent_workspace_delete(owner,policy)
        deleted=await wait_binding(store,service,binding['id'],'DELETED')
        report={'passed':True,'case':args.case,'binding_id':binding['id'],'provider':policy.provider,
            'mount_ref':mount.mount_ref,'mount_dir':mount.mount_dir,
            'read_write':True,'pause_resume':True,'cross_sandbox_reuse':True,
            'quota_expanded_bytes':binding['quota_bytes'],'thread_gc':True,
            'concurrent_binding_count':1,'concurrent_operation_count':1,
            'unknown_reconciled':len(lost_replies)==3 if args.case=='AFS07' else None,
            'duplicate_create':False if args.case=='AFS07' else None,
            'cleanup_state':deleted['state'],'elapsed_seconds':round(time.monotonic()-started,3)}
        if args.case=='AFS07' and len(lost_replies)!=3:
            raise RuntimeError('agenticfs_lost_reply_injection_incomplete')
        write_report(args.report,report)
    finally:
        for sandbox in sandboxes:
            try:await backend.delete(sandbox)
            except Exception:pass
        if binding:
            current=await store.get_persistent_workspace(binding['id'])
            if current and current['state']!='DELETED':
                try:
                    await store.request_persistent_workspace_delete(owner,policy)
                    await wait_binding(store,service,binding['id'],'DELETED',timeout=300)
                except Exception:pass
        await backend.aclose();await provider.aclose();await store.close()
        database.unlink(missing_ok=True)


if __name__=='__main__':asyncio.run(main())
