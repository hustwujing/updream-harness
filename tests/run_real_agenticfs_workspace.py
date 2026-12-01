#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import time
import uuid

from e2b import AsyncSandbox

from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.contracts.domain import Harness
from sandbox_harness.common.contracts.persistent_workspace import PersistentWorkspacePolicy
from sandbox_harness.common.contracts.sandbox_contracts import (
    SandboxCreateOutcomeUnknown,SandboxCreateRequest,SandboxProfile,SandboxScope)
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.sandbox.sandbox_aliyun import AliyunSandboxBackend
from sandbox_harness.services.allocation_worker.persistent_workspace_factory import (
    build_persistent_workspace_provider)
from sandbox_harness.services.allocation_worker.persistent_workspace_service import (
    PersistentWorkspaceService)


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
    parser.add_argument('--policy',default='deploy/persistent-workspace-policy.example.yaml')
    parser.add_argument('--report',default='.data/evidence/agenticfs-real.json')
    args=parser.parse_args();started=time.monotonic();identity=uuid.uuid4().hex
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
        binding=await store.ensure_persistent_workspace(owner,policy,authenticated=True)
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
        report={'passed':True,'binding_id':binding['id'],'provider':policy.provider,
            'mount_ref':mount.mount_ref,'mount_dir':mount.mount_dir,
            'read_write':True,'pause_resume':True,'cross_sandbox_reuse':True,
            'quota_expanded_bytes':binding['quota_bytes'],'thread_gc':True,
            'cleanup_state':deleted['state'],'elapsed_seconds':round(time.monotonic()-started,3)}
        target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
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
