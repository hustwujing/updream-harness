import asyncio
import hashlib
import json
import time
from datetime import timedelta
from pathlib import Path
import httpx
import pytest
from types import SimpleNamespace

from sandbox_harness.common.execution.turn_broker import (Broker, checkpoint_restore_error,
    reconcile_native_model_error)
from sandbox_harness.common.catalog.catalog import (HarnessCatalog)
from sandbox_harness.common.configuration.config import (Settings)
from sandbox_harness.common.contracts.domain import (EventKind, Harness, InteractionResponse, RuntimeEvent, RuntimeResult, ThreadCreate, TurnCreate, TurnInputCreate, TurnState, now)
from sandbox_harness.common.contracts.projectfs import (ProjectFSConfiguration,
    ProjectFSErrorCode,ProjectFSFailure)
from sandbox_harness.common.storage.objects import (ObjectStore)
from sandbox_harness.common.sandbox.pool import (SandboxPool)
from sandbox_harness.common.sandbox.runtime import (RuntimeStreamInterrupted,RuntimeTransferError,
    StagedRuntimeObject)
from sandbox_harness.common.sandbox.sandbox import (FakeSandboxBackend)
from sandbox_harness.common.contracts.sandbox_contracts import (SandboxCapabilities,
    SandboxCreateOutcomeUnknown, SandboxCreateRequest, SandboxHandle, SandboxProviderUnavailable)
from sandbox_harness.common.sandbox.sandbox_factory import (SandboxProfileResolver)
from test_support.legacy_store import (Store)
from test_support.checkpoints import (checkpoint_bytes)


class Runtime:
    def __init__(self): self.project_files=[];self.user_skills=[]
    async def inject(self, sandbox, **kwargs): pass
    async def configure_user_skills(self,sandbox,skills,**kwargs):
        loader=kwargs.get("content_loader")
        if loader:
            for skill in skills:
                for item in skill["files"]:item["content"]=await loader(item)
        self.user_skills=skills;return {
        "configured":True,"skill_count":len(skills)}
    async def restore(self, sandbox, archive, *, size):
        self.restored=b''.join([chunk async for chunk in archive])
    async def put_attachment(self,sandbox,name,data,mime,progress=None):
        if progress:await progress(len(data))
    async def put_project_file(self, sandbox, path, data, mime): self.project_files.append((path,data,mime))
    async def put_project_file_stream(self,sandbox,path,content,*,size,mime):
        data=b''.join([part async for part in content])
        self.project_files.append((path,data,mime))
        return {'path':'/workspace/project/'+path,'bytes':len(data),
            'sha256':hashlib.sha256(data).hexdigest()}
    async def reset_project_files(self, sandbox): pass
    async def project_file_manifest(self,sandbox):return {'items':[],'truncated':False,'unsafe':False}
    async def delete_project_file(self,sandbox,path):return {'path':path,'deleted':True}
    async def run(self, sandbox, **kwargs):
        if skill_id:=getattr(self,"required_skill_id",""):
            yield RuntimeEvent(kind=EventKind.USER_SKILL_USED,payload={
                "skill_id":skill_id,"slug":"private","script":""})
        yield RuntimeEvent(kind=EventKind.TEXT_DELTA, payload={"text": "done"})
        yield RuntimeEvent(kind=EventKind.TOOL_FINISHED, payload={"name": "write", "result": "ok"})
        yield RuntimeResult(status="completed", native_thread_id="native-1")
    @staticmethod
    def stage(data):
        root=Path.cwd()/'.data'/'tmp'/'test-runtime';root.mkdir(parents=True,exist_ok=True)
        path=root/(__import__('uuid').uuid4().hex);path.write_bytes(data)
        return StagedRuntimeObject(path,len(data),hashlib.sha256(data).hexdigest())
    async def checkpoint(self, sandbox, *, maximum): return self.stage(checkpoint_bytes())
    async def artifacts(self, sandbox, expected_batch_id): return [{"path": "result.txt", "mime": "text/plain",
        "size":6,"sha256":hashlib.sha256(b"result").hexdigest()}]
    async def artifact(self, sandbox, path, *, maximum): return self.stage(b"result")
    async def cancel(self, sandbox): return {"cancelled": True, "native_thread_id": "native-1"}


def test_checkpoint_restore_error_classifies_transient_transport_without_private_detail():
    request=httpx.Request('PUT','https://private.runtime/v1/checkpoint')
    transient=checkpoint_restore_error(httpx.ReadError('private detail',request=request))
    rejected=checkpoint_restore_error(httpx.HTTPStatusError('private detail',request=request,
        response=httpx.Response(400,request=request)))
    assert transient.error_code=='sandbox_workspace_restore_unavailable'
    assert rejected.error_code=='checkpoint_restore_failed'
    assert 'private' not in str(transient) and 'private' not in str(rejected)


async def test_attachment_transport_failure_is_stable_and_pre_execution(tmp_path):
    objects=ObjectStore(tmp_path/'objects');data=b'large-input';reference,digest=objects.put(data)
    class FailedRuntime:
        async def put_attachment(self,*args,**kwargs):
            raise httpx.ReadError('private endpoint reset',request=httpx.Request('PUT','https://private'))
    broker=object.__new__(Broker);broker.objects=objects;broker.runtime=FailedRuntime()
    broker.settings=SimpleNamespace(max_attachment_bytes=1024)
    attachment=SimpleNamespace(object_ref=reference,size=len(data),name='input.mov',
        mime='video/quicktime',sha256=digest)
    with pytest.raises(RuntimeTransferError) as caught:
        await broker._materialize_attachments(SimpleNamespace(),[attachment])
    assert getattr(caught.value,'error_code','')=='attachment_transfer_failed'
    assert 'private' not in str(caught.value)


async def test_attachment_materialization_projects_bounded_byte_progress(tmp_path):
    objects=ObjectStore(tmp_path/'objects');data=b'x'*(10*1024*1024);reference,digest=objects.put(data)
    phases=[]
    class ProgressRuntime:
        async def put_attachment(self,sandbox,name,body,mime,progress=None):
            for current in (4*1024*1024,8*1024*1024,len(body)):await progress(current)
    class Store:
        async def set_turn_environment_phase(self,turn_id,phase,**kwargs):
            phases.append((phase,kwargs))
    broker=object.__new__(Broker);broker.objects=objects;broker.runtime=ProgressRuntime()
    broker.store=Store();broker.instance_id='worker';broker.leases={'turn':3}
    broker.settings=SimpleNamespace(max_attachment_bytes=20*1024*1024)
    attachment=SimpleNamespace(object_ref=reference,size=len(data),name='input.mov',
        mime='video/quicktime',sha256=digest)
    await broker._materialize_attachments(SimpleNamespace(),[attachment],'turn')
    assert phases[0]==('materializing_input',{'current':0,'total':1,
        'bytes_current':0,'bytes_total':len(data),'lease_owner':'worker',
        'recovery_generation':3})
    assert phases[-1][1]['current']==phases[-1][1]['total']==1
    assert phases[-1][1]['bytes_current']==phases[-1][1]['bytes_total']==len(data)
    assert len(phases)<=5


async def test_background_control_resolves_owner_scoped_active_sandbox_across_processes():
    backend=FakeSandboxBackend()
    sandbox=await backend.create(Harness.CODEX,"fake:preview")
    turn=SimpleNamespace(id="turn",thread_id="thread",state=TurnState.RUNNING,
        sandbox_id=sandbox.id,sandbox_handle_json=json.dumps(sandbox.handle.to_mapping()),
        runtime_execution_id="execution")
    class Store:
        async def get_turn_for_owner(self,turn_id,owner_id):
            return turn if turn_id=="turn" and owner_id=="owner" else None
    class BackgroundRuntime:
        calls=[]
        async def background_jobs(self,value):
            self.calls.append(("list",value.id))
            return [{"id":"current","execution_id":"execution"},
                {"id":"old","execution_id":"previous"}]
        async def stop_background_service(self,value,job_id):
            self.calls.append(("stop",value.id,job_id))
            return {"id":job_id,"status":"stopped"}
    broker=object.__new__(Broker)
    broker.store=Store();broker.pool=SimpleNamespace(backend=backend)
    broker.runtime=BackgroundRuntime();broker.active_sandboxes={}
    assert await broker.background_jobs("turn","owner")==[
        {"id":"current","execution_id":"execution"}]
    assert (await broker.stop_background_service("turn","current","owner"))["status"]=="stopped"
    assert broker.runtime.calls==[("list",sandbox.id),("stop",sandbox.id,"current")]
    with pytest.raises(KeyError):
        await broker.stop_background_service("turn","current","foreign")
    turn.state=TurnState.COMPLETED
    assert await broker.background_jobs("turn","owner")==[]


@pytest.mark.parametrize(('concurrency','expected_active'),[(1,1),(3,3)])
async def test_project_file_materialization_uses_configured_bounded_streaming_concurrency(
        tmp_path,concurrency,expected_active):
    objects=ObjectStore(tmp_path/'objects')
    values=[]
    for index in range(6):
        data=(f'file-{index}-'.encode()*1024);reference,digest=objects.put(data)
        values.append(SimpleNamespace(id=f'file-{index}',path=f'assets/file-{index}.bin',
            object_ref=reference,sha256=digest,size=len(data),mime='application/octet-stream'))
    class StreamingRuntime:
        active=0;maximum=0;received={}
        async def put_project_file_stream(self,sandbox,path,content,*,size,mime):
            self.active+=1;self.maximum=max(self.maximum,self.active)
            try:
                await asyncio.sleep(.01)
                data=b''.join([part async for part in content]);self.received[path]=data
                return {'path':'/workspace/project/'+path,'bytes':len(data),
                    'sha256':hashlib.sha256(data).hexdigest()}
            finally:self.active-=1
    runtime=StreamingRuntime();broker=object.__new__(Broker)
    broker.objects=objects;broker.runtime=runtime
    broker.settings=Settings(_env_file=None,data_root=tmp_path,backend='fake',
        runtime_project_file_concurrency=concurrency)
    phases=[]
    class PhaseStore:
        async def set_turn_environment_phase(self,turn_id,phase,**kwargs):
            phases.append((turn_id,phase,kwargs))
    broker.store=PhaseStore();broker.leases={'turn':7};broker.instance_id='worker'
    await broker._materialize_project_files(
        SimpleNamespace(id='sandbox'),values,turn_id='turn')
    assert runtime.maximum==expected_active
    assert set(runtime.received)=={value.path for value in values}
    assert phases[0][1:] == ('materializing_project_files',{
        'current':0,'total':6,'bytes_current':0,
        'bytes_total':sum(value.size for value in values),
        'lease_owner':'worker','recovery_generation':7})
    assert phases[-1][2]['current']==phases[-1][2]['total']==6
    assert phases[-1][2]['bytes_current']==phases[-1][2]['bytes_total']


async def test_lazy_project_file_selection_uses_backend_capability_not_provider_name(tmp_path):
    class Backend:
        provider="future-sandbox-provider"
        capabilities=SandboxCapabilities(native_idempotency=True,scoped_inventory=True,
            arbitrary_ports=True,ttl_renewal=True,authenticated_runtime_http=True,
            delete_convergence=True,pause_resume=False,lazy_project_files_fuse=True)
    class LazyRuntime:
        calls=[]
        async def configure_projectfs(self,sandbox,**kwargs):
            self.calls.append(kwargs)
            return ProjectFSConfiguration(True,files=len(kwargs["entries"]),bytes=7)
    phases=[]
    class Store:
        async def set_turn_environment_phase(self,turn_id,phase,**kwargs):
            phases.append((phase,kwargs))
    broker=object.__new__(Broker);broker.pool=SimpleNamespace(backend=Backend())
    broker.runtime=LazyRuntime();broker.store=Store();broker.instance_id="worker"
    broker.leases={"turn":3};broker.settings=Settings(_env_file=None,data_root=tmp_path,
        backend="fake",runtime_projectfs_cache_max_bytes=64*1024*1024)
    value=SimpleNamespace(project_file_id="file",path="assets/a.bin",object_ref="sha256:"+"a"*64,
        sha256="a"*64,size=7,mime="application/octet-stream",version=2)
    result=await broker._prepare_turn_project_files(SimpleNamespace(id="sandbox"),[value],
        turn_id="turn",generation=3)
    assert result=={"mode":"lazy","files":1,"bytes":7}
    assert broker.runtime.calls[0]["entries"][0]["project_file_id"]=="file"
    assert broker.runtime.calls[0]["fetch_concurrency"]==4
    assert broker.runtime.calls[0]["fetch_chunk_bytes"]==8*1024*1024
    assert phases[0][0]==phases[-1][0]=="mounting_project_files"


async def test_lazy_project_file_fallback_requires_explicit_structured_permission(tmp_path):
    objects=ObjectStore(tmp_path/"objects");reference,digest=objects.put(b"payload")
    class Backend:
        provider="another-provider"
        capabilities=SandboxCapabilities(native_idempotency=True,scoped_inventory=True,
            arbitrary_ports=True,ttl_renewal=True,authenticated_runtime_http=True,
            delete_convergence=True,pause_resume=False,lazy_project_files_fuse=True)
    class FallbackRuntime(Runtime):
        disabled=0
        async def configure_projectfs(self,sandbox,**kwargs):
            return ProjectFSConfiguration(False,failure=ProjectFSFailure(
                ProjectFSErrorCode.MOUNT_UNAVAILABLE,"FUSE is unavailable",
                fallback_allowed=True))
        async def disable_projectfs(self,sandbox):self.disabled+=1;return True
    phases=[];warnings=[]
    class Store:
        async def set_turn_environment_phase(self,turn_id,phase,**kwargs):phases.append(phase)
        async def append_event(self,turn_id,kind,payload,**kwargs):warnings.append(payload)
    broker=object.__new__(Broker);broker.pool=SimpleNamespace(backend=Backend())
    broker.runtime=FallbackRuntime();broker.store=Store();broker.objects=objects
    broker.instance_id="worker";broker.leases={"turn":5}
    broker.settings=Settings(_env_file=None,data_root=tmp_path,backend="fake",
        runtime_projectfs_cache_max_bytes=64*1024*1024)
    value=SimpleNamespace(id="file",project_file_id="file",path="assets/a.bin",
        object_ref=reference,sha256=digest,size=7,mime="application/octet-stream",version=1)
    result=await broker._prepare_turn_project_files(
        SimpleNamespace(id="sandbox",reused=False),[value],turn_id="turn",generation=5)
    assert result["mode"]=="eager" and result["fallback"]=="projectfs_mount_unavailable"
    assert broker.runtime.disabled==1 and broker.runtime.project_files==[
        ("assets/a.bin",b"payload","application/octet-stream")]
    assert warnings==[{"code":"projectfs_fallback_eager",
        "cause_code":"projectfs_mount_unavailable","detail":"FUSE is unavailable"}]


async def test_projectfs_publish_collection_is_ordered_verified_and_acknowledged(tmp_path):
    objects=ObjectStore(tmp_path/"objects");payloads=[b"version-two",b"version-three"]
    rows=[{"publish_id":character*32,"sequence":index+1,"turn_id":"c"*32,
        "source_path":"assets/a.txt","sha256":hashlib.sha256(payload).hexdigest(),
        "size":len(payload),"mime":"text/plain"}
        for index,(character,payload) in enumerate(zip("ab",payloads))]
    class Backend:
        capabilities=SandboxCapabilities(native_idempotency=True,scoped_inventory=True,
            arbitrary_ports=True,ttl_renewal=True,authenticated_runtime_http=True,
            delete_convergence=True,pause_resume=False,lazy_project_files_fuse=True)
    class PublishRuntime:
        sealed=0;acks=[]
        async def seal_projectfs(self,sandbox):self.sealed+=1;return []
        async def projectfs_publishes(self,sandbox):return rows
        async def projectfs_publish_content(self,sandbox,publish_id,*,maximum):
            payload=payloads[0 if publish_id.startswith("a") else 1]
            assert len(payload)<=maximum;return Runtime.stage(payload)
        async def acknowledge_projectfs_publish(self,sandbox,publish_id,digest):
            self.acks.append((publish_id,digest));return {"acknowledged":True,
                "checkout_cleaned":publish_id.startswith("b")}
    class Store:
        versions=[]
        async def publish_project_file_version(self,thread_id,authority_turn_id,**kwargs):
            self.versions.append((thread_id,authority_turn_id,kwargs))
            return SimpleNamespace(id=kwargs["publish_id"]),True
    broker=object.__new__(Broker);broker.pool=SimpleNamespace(backend=Backend())
    broker.runtime=PublishRuntime();broker.store=Store();broker.objects=objects
    broker.instance_id="worker";broker.leases={"turn":9}
    broker.settings=Settings(_env_file=None,data_root=tmp_path,backend="fake",
        runtime_projectfs_cache_max_bytes=64*1024*1024)
    count=await broker._collect_projectfs_publishes(SimpleNamespace(id="sandbox"),
        "thread","turn",seal=True)
    assert count==2 and broker.runtime.sealed==1
    assert [value[2]["publish_id"] for value in broker.store.versions]==["a"*32,"b"*32]
    assert [value[0] for value in broker.runtime.acks]==["a"*32,"b"*32]
    assert all(objects.size("sha256:"+row["sha256"],maximum=100)==row["size"] for row in rows)


async def test_reused_sandbox_synchronizes_project_files_by_individual_identity(tmp_path):
    objects=ObjectStore(tmp_path/'objects');values=[];payloads={}
    for index in range(3):
        data=(f'current-{index}'.encode()*1024);reference,digest=objects.put(data)
        value=SimpleNamespace(id=f'file-{index}',path=f'assets/file-{index}.bin',
            object_ref=reference,sha256=digest,size=len(data),mime='application/octet-stream')
        values.append(value);payloads[value.path]=data
    old=b'old-version';extra=b'extra'
    class IncrementalRuntime:
        reset_calls=0;uploaded={};deleted=[]
        async def project_file_manifest(self,sandbox):return {'truncated':False,'unsafe':False,'items':[
            {'path':values[0].path,'size':values[0].size,'sha256':values[0].sha256},
            {'path':values[1].path,'size':len(old),'sha256':hashlib.sha256(old).hexdigest()},
            {'path':'artifacts/obsolete.bin','size':len(extra),'sha256':hashlib.sha256(extra).hexdigest()}]}
        async def reset_project_files(self,sandbox):self.reset_calls+=1
        async def put_project_file_stream(self,sandbox,path,content,*,size,mime):
            data=b''.join([part async for part in content]);self.uploaded[path]=data
            return {'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
        async def delete_project_file(self,sandbox,path):
            self.deleted.append(path);return {'path':path,'deleted':True}
    phases=[]
    class PhaseStore:
        async def set_turn_environment_phase(self,turn_id,phase,**kwargs):phases.append(phase)
    broker=object.__new__(Broker);broker.objects=objects;broker.runtime=IncrementalRuntime()
    broker.store=PhaseStore();broker.leases={'turn':1};broker.instance_id='worker'
    broker.settings=Settings(_env_file=None,data_root=tmp_path,backend='fake',
        runtime_project_file_concurrency=2)
    result=await broker._prepare_project_files(
        SimpleNamespace(id='sandbox',reused=True),values,turn_id='turn')
    assert result=={'reused':1,'updated':1,'added':1,'deleted':1,
        'reset':False,'reason':'incremental'}
    assert broker.runtime.reset_calls==0
    assert broker.runtime.deleted==['artifacts/obsolete.bin']
    assert broker.runtime.uploaded=={
        values[1].path:payloads[values[1].path],values[2].path:payloads[values[2].path]}
    assert phases==['verifying_project_files','reusing_project_files',
        'deleting_project_files','deleting_project_files','updating_project_files',
        'updating_project_files','adding_project_files','adding_project_files']


@pytest.mark.parametrize('manifest',[{'truncated':True,'unsafe':False,'items':[]},
    {'truncated':False,'unsafe':True,'items':[]}])
async def test_untrusted_reused_manifest_falls_back_to_full_reset(tmp_path,manifest):
    objects=ObjectStore(tmp_path/'objects');data=b'authoritative';reference,digest=objects.put(data)
    value=SimpleNamespace(id='file',path='assets/file.bin',object_ref=reference,
        sha256=digest,size=len(data),mime='application/octet-stream')
    class RuntimeWithUntrustedManifest:
        reset_calls=0;uploaded=[]
        async def project_file_manifest(self,sandbox):return manifest
        async def reset_project_files(self,sandbox):self.reset_calls+=1
        async def put_project_file_stream(self,sandbox,path,content,*,size,mime):
            body=b''.join([part async for part in content]);self.uploaded.append(path)
            return {'bytes':len(body),'sha256':hashlib.sha256(body).hexdigest()}
    class Store:
        async def set_turn_environment_phase(self,*args,**kwargs):pass
    broker=object.__new__(Broker);broker.objects=objects;broker.runtime=RuntimeWithUntrustedManifest()
    broker.store=Store();broker.leases={'turn':1};broker.instance_id='worker'
    broker.settings=Settings(_env_file=None,data_root=tmp_path,backend='fake')
    result=await broker._prepare_project_files(
        SimpleNamespace(id='sandbox',reused=True),[value],turn_id='turn')
    assert result['reset'] is True and broker.runtime.reset_calls==1
    assert broker.runtime.uploaded==[value.path]


def sandbox_handle_json(sandbox):
    return json.dumps(sandbox.handle.to_mapping(),sort_keys=True,separators=(",",":"))


async def test_orphan_reaper_keeps_provisioning_job_sandbox():
    sandbox=SimpleNamespace(id='sandbox-job',handle=SandboxHandle(provider='fake',
        sandbox_id='sandbox-job',allocation_id='job-live',profile_key='a'*63,
        revision='revision-1'),metadata={'sandbox-harness.io/turn':'job-live'})
    class Backend:
        deleted=[]
        async def delete(self,value):self.deleted.append(value.id)
    backend=Backend()
    pool=SimpleNamespace(backend=backend,retry_deletions=lambda:None)
    async def retry():return None
    async def empty():return set()
    async def owned():return [sandbox]
    async def managed_keys():return set()
    pool.retry_deletions=retry;pool.managed_sandbox_ids=empty;pool.managed_sandbox_keys=managed_keys
    pool.sandbox_key=lambda value:(value.handle.provider,value.handle.sandbox_id);pool.list_owned=owned
    store=SimpleNamespace(nonterminal_turn_sandbox_ids=empty,
        active_sandbox_control_ids=empty,
        active_job_sandbox_ids=empty,nonterminal_job_ids=lambda:None)
    async def live_jobs():return {'job-live'}
    async def job_sandboxes():return {sandbox.id}
    store.nonterminal_job_ids=live_jobs;store.active_job_sandbox_ids=job_sandboxes
    async def active_keys():return {('fake',sandbox.id)}
    store.active_sandbox_keys=active_keys
    broker=SimpleNamespace(pool=pool,store=store,active_sandboxes={})
    await Broker.cleanup_startup_orphans(broker)
    assert backend.deleted==[]


async def test_orphan_reaper_keeps_durable_turn_sandbox_when_provider_metadata_is_stale():
    sandbox=SimpleNamespace(id="durable-sandbox",handle=SandboxHandle(provider="fake",
        sandbox_id="durable-sandbox",allocation_id="turn",profile_key="a"*63,
        revision="revision-1"),metadata={
        "sandbox-harness.io/turn":"original-turn"})
    class Backend:
        deleted=[]
        async def delete(self,value):self.deleted.append(value.id)
    backend=Backend()
    async def retry():return None
    async def empty():return set()
    async def active_sandbox():return {sandbox.id}
    async def owned():return [sandbox]
    async def managed_keys():return set()
    async def active_keys():return {("fake",sandbox.id)}
    pool=SimpleNamespace(backend=backend,retry_deletions=retry,managed_sandbox_ids=empty,
        managed_sandbox_keys=managed_keys,
        sandbox_key=lambda value:(value.handle.provider,value.handle.sandbox_id),list_owned=owned)
    store=SimpleNamespace(nonterminal_turn_sandbox_ids=active_sandbox,active_sandbox_control_ids=empty,
        active_job_sandbox_ids=empty,nonterminal_job_ids=empty,active_sandbox_keys=active_keys)
    broker=SimpleNamespace(pool=pool,store=store,active_sandboxes={})
    await Broker.cleanup_startup_orphans(broker)
    assert backend.deleted==[]


async def test_turn_inventory_uses_durable_id_when_provider_turn_metadata_is_stale():
    sandbox=SimpleNamespace(id="durable-sandbox")
    handle=SandboxHandle(provider="fake",sandbox_id=sandbox.id,allocation_id="current-turn",
        profile_key="a"*63,revision="revision-1")
    class Backend:
        async def get(self,value):
            assert value==handle
            return sandbox
    broker=Broker.__new__(Broker)
    broker.pool=SimpleNamespace(backend=Backend())
    rows=await broker._turn_inventory(SimpleNamespace(id="current-turn",sandbox_id=sandbox.id,
        sandbox_handle_json=json.dumps(handle.to_mapping())))
    assert rows==[sandbox]


async def test_turn_inventory_rejects_nonterminal_sandbox_without_handle():
    broker=Broker.__new__(Broker);broker.pool=SimpleNamespace(backend=SimpleNamespace())
    with pytest.raises(RuntimeError,match="handle_missing"):
        await broker._turn_inventory(SimpleNamespace(id="current-turn",sandbox_id="sandbox" ,
            sandbox_handle_json=""))


async def test_runtime_diagnostics_are_incremental_and_report_counter_deltas(monkeypatch):
    import logging
    import sandbox_harness.common.execution.turn_broker as broker_module
    import sandbox_harness.common.observability.telemetry_ingest as ingest
    snapshots=[
        {'instance_id':'runtime-1','retained_from':1,'last_sequence':1,
            'records':[{'sequence':1}],'stats':{'dropped_records':4,'export_failures':1}},
        {'instance_id':'runtime-1','retained_from':1,'last_sequence':2,
            'records':[{'sequence':2}],'stats':{'dropped_records':4,'export_failures':1}},
    ]
    class RuntimeDiagnostics:
        def __init__(self):self.after=[]
        async def diagnostics(self,sandbox,after):
            self.after.append(after);return snapshots.pop(0)
    runtime=RuntimeDiagnostics();events=[]
    monkeypatch.setattr(broker_module,'telemetry',lambda:object())
    monkeypatch.setattr(broker_module,'event',lambda name,**fields:events.append((name,fields)))
    monkeypatch.setattr(ingest,'import_snapshot',lambda target,snapshot,sandbox:len(snapshot['records']))
    broker=Broker.__new__(Broker);broker.runtime=runtime;broker._runtime_diagnostics={}
    sandbox=SimpleNamespace(id='sandbox-1',turn_id='turn',thread_id='thread',metadata={})
    await broker._collect_runtime_logs(sandbox);await broker._collect_runtime_logs(sandbox)
    assert runtime.after==[0,1]
    collected=[fields for name,fields in events if name=='runtime.logs.collected']
    assert collected[0]['dropped_count']==4 and collected[0]['export_failures']==1
    assert collected[1]['dropped_count']==0 and collected[1]['export_failures']==0
    assert collected[1]['level']==logging.INFO
    assert collected[1]['reason']=='runtime_turn_delta'


async def test_runtime_diagnostics_handle_instance_reset_rotation_and_bound(monkeypatch):
    import sandbox_harness.common.execution.turn_broker as broker_module
    import sandbox_harness.common.observability.telemetry_ingest as ingest
    class RuntimeDiagnostics:
        def __init__(self):self.after=[];self.snapshots=[]
        async def diagnostics(self,sandbox,after):
            self.after.append(after);return self.snapshots.pop(0)
    runtime=RuntimeDiagnostics();events=[]
    monkeypatch.setattr(broker_module,'telemetry',lambda:object())
    monkeypatch.setattr(broker_module,'event',lambda name,**fields:events.append((name,fields)))
    monkeypatch.setattr(ingest,'import_snapshot',lambda target,snapshot,sandbox:len(snapshot['records']))
    broker=Broker.__new__(Broker);broker.runtime=runtime;broker._runtime_diagnostics={}
    sandbox=SimpleNamespace(id='sandbox-reset',turn_id='turn',thread_id='thread',metadata={})
    runtime.snapshots=[{'instance_id':'runtime-1','retained_from':1,'last_sequence':9,
        'records':[{'sequence':9}],'stats':{'disk_errors':7}}]
    await broker._collect_runtime_logs(sandbox)
    runtime.snapshots=[
        {'instance_id':'runtime-2','retained_from':1,'last_sequence':2,'records':[],
            'stats':{'disk_errors':2}},
        {'instance_id':'runtime-2','retained_from':1,'last_sequence':2,
            'records':[{'sequence':1},{'sequence':2}],'stats':{'disk_errors':2}},
    ]
    await broker._collect_runtime_logs(sandbox)
    assert runtime.after[-2:]==[9,0]
    assert broker._runtime_diagnostics['sandbox-reset'].cursor==2
    runtime.snapshots=[{'instance_id':'runtime-2','retained_from':5,'last_sequence':5,
        'records':[{'sequence':5}],'stats':{'disk_errors':1}}]
    await broker._collect_runtime_logs(sandbox)
    assert broker._runtime_diagnostics['sandbox-reset'].cursor==5
    last=[fields for name,fields in events if name=='runtime.logs.collected'][-1]
    assert last['disk_errors']==1

    for index in range(513):
        runtime.snapshots=[{'instance_id':f'instance-{index}','retained_from':1,
            'last_sequence':0,'records':[],'stats':{}}]
        await broker._collect_runtime_logs(SimpleNamespace(id=f'sandbox-{index}',turn_id='',
            thread_id='',metadata={}))
    assert len(broker._runtime_diagnostics)==512
    assert 'sandbox-0' not in broker._runtime_diagnostics


class PausableRuntime(Runtime):
    def __init__(self):
        super().__init__(); self.started = asyncio.Event(); self.cancelled = 0

    async def run(self, sandbox, **kwargs):
        self.started.set()
        await asyncio.Event().wait()
        yield RuntimeResult(status="completed", native_thread_id="native-pause")

    async def cancel(self, sandbox):
        self.cancelled += 1
        return {"cancelled": True, "native_thread_id": "native-pause",
            "execution_id": "paused-execution"}


class SlowPauseRuntime(PausableRuntime):
    def __init__(self):
        super().__init__(); self.pause_started = asyncio.Event()

    async def cancel(self, sandbox):
        self.cancelled += 1; self.pause_started.set(); await asyncio.sleep(.1)
        return {"cancelled": True, "native_thread_id": "native-pause",
            "execution_id": "paused-execution"}


class FailingRuntime(Runtime):
    async def run(self, sandbox, **kwargs):
        yield RuntimeResult(status="failed", error_code="harness_exit", error_detail="native process exited")


class TaskDecisionRuntime(Runtime):
    def __init__(self):super().__init__();self.calls=0
    async def run(self,sandbox,**kwargs):
        self.calls+=1
        if self.calls==1:
            yield RuntimeResult(status="completed",native_thread_id="native-1",
                task_decision="continue",task_decision_payload={"decision":"continue",
                    "reason":"unfinished","next_step":"finish"})
        else:
            yield RuntimeResult(status="completed",native_thread_id="native-1",
                task_decision="complete",task_decision_payload={"decision":"complete",
                    "summary":"finished","deliverable":[],"validation":[]})


async def test_task_continue_creates_durable_follower_before_success(tmp_path):
    from sandbox_harness.common.db.core import CoreRepository
    settings=Settings(data_root=tmp_path,database_url="sqlite+aiosqlite:///"+str(tmp_path/"task.db"),
        backend="fake",gateway_signing_key="k"*32,gateway_url="http://127.0.0.1:9")
    store=CoreRepository(settings.database_url,namespace="task-continuation-test")
    await store.initialize();objects=ObjectStore(tmp_path/"objects")
    backend=FakeSandboxBackend();pool=SandboxPool(backend,{h:"" for h in Harness},{h:0 for h in Harness})
    catalog=HarnessCatalog();runtime=TaskDecisionRuntime();broker=Broker(
        settings,store,objects,pool,runtime,catalog)
    try:
        profile=catalog.resolve("codex","gpt-5.6","standard");owner="a"*64
        task_id=await store.reserve_internal_task(owner,"client","key","d"*64,profile,"task")
        first=await broker.submit(task_id,TurnCreate(message="work",idempotency_key="first-turn"))
        async with asyncio.timeout(10):
            while True:
                task=await store.get_internal_task(task_id,owner)
                turns=await store.list_turns(task_id,owner)
                if (task.completion_state=="SUCCEEDED" and len(turns)==2
                        and all(turn.state==TurnState.COMPLETED for turn in turns)
                        and not broker.tasks):break
                await asyncio.sleep(.02)
        assert runtime.calls==2
        assert [turn.state for turn in turns]==[TurnState.COMPLETED,TurnState.COMPLETED]
        assert turns[1].internal and turns[1].idempotency_key=="task-auto-continuation-"+first.id
    finally:
        await broker.close();await pool.close();await store.close()


async def test_broker_materializes_exact_frozen_private_skill_for_same_thread_turn(tmp_path):
    from sandbox_harness.common.db.core import CoreRepository
    settings=Settings(data_root=tmp_path,database_url="sqlite+aiosqlite:///"+str(tmp_path/"private.db"),
        backend="fake",gateway_signing_key="k"*32,gateway_url="http://127.0.0.1:9")
    store=CoreRepository(settings.database_url,namespace="private-skill-test");await store.initialize()
    objects=ObjectStore(tmp_path/"objects");content=b"---\nname: private\ndescription: test\n---\n"
    object_ref,digest=objects.put(content);runtime=Runtime();backend=FakeSandboxBackend()
    pool=SandboxPool(backend,{h:"" for h in Harness},{h:0 for h in Harness});catalog=HarnessCatalog()
    broker=Broker(settings,store,objects,pool,runtime,catalog)
    try:
        profile=catalog.resolve("codex","gpt-5.6","standard");owner="a"*64
        skill=await store.create_user_skill(owner,"private","Private","test",{
            "object_ref":object_ref,"sha256":digest,"size":len(content),"mime":"text/markdown"})
        published=await store.publish_user_skill(skill["id"],owner)
        runtime.required_skill_id=skill["id"]
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model),profile,owner)
        turn=await broker.submit(thread.id,TurnCreate(message="use",idempotency_key="private-turn",
            user_skill_ids=[skill["id"]]))
        async with asyncio.timeout(10):
            while turn.id in broker.tasks:await asyncio.sleep(.02)
        current=await store.get_turn(turn.id)
        assert runtime.user_skills,(current.state,current.error_code,current.error_detail)
        assert runtime.user_skills[0]["version_id"]==published["version_id"]
        assert runtime.user_skills[0]["files"][0]["content"]==content
        runtime.required_skill_id=""
        ignored=await broker.submit(thread.id,TurnCreate(message="ignore",
            idempotency_key="private-turn-ignored",delivery_mode="queue",
            user_skill_ids=[skill["id"]]))
        async with asyncio.timeout(10):
            while ignored.id in broker.tasks:await asyncio.sleep(.02)
        ignored=await store.get_turn(ignored.id)
        assert ignored.state==TurnState.FAILED and ignored.error_code=="required_user_skill_not_used"
    finally:await broker.close();await pool.close();await store.close()


async def test_generic_native_429_recovers_local_budget_identity_only():
    class StoreStub:
        async def latest_model_activity_error(self,turn_id):return 'model_token_budget_exhausted'
    store=StoreStub()
    assert await reconcile_native_model_error(store,'turn','model_rate_limited','last status 429') == (
        'model_token_budget_exhausted','model_token_budget_exhausted')
    assert await reconcile_native_model_error(store,'turn','model_service_overloaded','upstream 503') == (
        'model_service_overloaded','upstream 503')


async def test_broker_close_preserves_sandbox_that_was_active_before_task_cancellation(tmp_path):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "close.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9")
    store = Store(settings.database_url); await store.initialize(); objects = ObjectStore(tmp_path / "objects")
    backend = FakeSandboxBackend(); pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    broker = Broker(settings, store, objects, pool, Runtime(), HarnessCatalog())
    sandbox = await pool.acquire(thread_id="thread", turn_id="turn", harness=Harness.CLAUDE, environment={})
    broker.active_sandboxes["turn"] = sandbox
    try:
        preserve = await broker.close()
        await pool.close(preserve_sandbox_keys=preserve)
        assert preserve == {pool.sandbox_key(sandbox)}
        assert sandbox.id in backend.items
    finally:
        await backend.delete(sandbox)
        await store.close()


@pytest.mark.parametrize("finish_during_grace", [True, False])
async def test_graceful_broker_close_waits_for_primary_sandbox_create_receipt(
        tmp_path, finish_during_grace):
    from sandbox_harness.common.db.core import CoreRepository

    class Backend(FakeSandboxBackend):
        def __init__(self):
            super().__init__()
            self.create_started = asyncio.Event()
            self.allow_create = asyncio.Event()
            self.create_cancelled = False
            self.creates = 0

        async def create(self, request):
            self.create_started.set()
            try:
                await self.allow_create.wait()
            except asyncio.CancelledError:
                self.create_cancelled = True
                raise
            self.creates += 1
            return await super().create(request)

    settings = Settings(data_root=tmp_path, backend="fake", gateway_signing_key="k" * 32)
    backend = Backend()
    store = CoreRepository("sqlite+aiosqlite:///" + str(tmp_path / "drain.db"),
        namespace=backend.namespace)
    await store.initialize()
    catalog = HarnessCatalog()
    pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness},
        ownership=store.ownership)
    broker = Broker(settings, store, ObjectStore(tmp_path / "objects"), pool, Runtime(), catalog)
    try:
        profile = catalog.resolve("codex", "gpt-5.6", "standard")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CODEX, model=profile.model),
            profile, "owner")
        turn = await broker.submit(thread.id, TurnCreate(message="start", idempotency_key="drain-create"))
        await asyncio.wait_for(backend.create_started.wait(), 3)
        closing = asyncio.create_task(broker.close(
            sandbox_acquire_grace_seconds=2 if finish_during_grace else .05))
        await asyncio.sleep(.05)
        if finish_during_grace:
            assert not closing.done() and not backend.create_cancelled
            backend.allow_create.set()
        await asyncio.wait_for(closing, 3)
        identity = store.ownership.identity(backend.provider, turn.id)
        owned = await store.ownership.get(identity)
        assert owned is not None
        if not finish_during_grace:
            assert backend.create_cancelled and not owned["handle"] and backend.creates == 0
            return
        assert not backend.create_cancelled and owned["handle"]
        recovered = Broker(settings, store, ObjectStore(tmp_path / "objects"), pool,
            Runtime(), catalog)
        await recovered.reconcile()
        if turn.id in recovered.tasks:
            await asyncio.wait_for(recovered.tasks[turn.id], 3)
        assert (await store.get_turn(turn.id)).state == TurnState.COMPLETED
        assert backend.creates == 1
        await recovered.close()
    finally:
        backend.allow_create.set()
        await broker.close()
        await pool.close()
        await store.close()


class InterruptedRuntime(Runtime):
    async def run(self, sandbox, **kwargs):
        yield RuntimeEvent(kind=EventKind.TEXT_DELTA, payload={"text": "partial"})
        raise RuntimeStreamInterrupted("runtime endpoint temporarily unavailable")


class AppendedInputRuntime(Runtime):
    def __init__(self):
        self.release = asyncio.Event()
        self.messages = []

    async def run(self, sandbox, **kwargs):
        self.messages.append(kwargs["message"])
        if len(self.messages) == 1:
            await self.release.wait()
        yield RuntimeEvent(kind=EventKind.TEXT_DELTA, payload={"text": "done " + kwargs["message"]})
        yield RuntimeResult(status="completed", native_thread_id="native-appended")


class LiveInputRuntime(AppendedInputRuntime):
    def __init__(self):
        super().__init__(); self.live_inputs = []; self.live_input_ids = []

    async def append_input(self, sandbox, **kwargs):
        self.live_inputs.append(kwargs["message"]); self.live_input_ids.append(kwargs["input_id"])
        self.release.set(); return "native_stream"

    async def run(self, sandbox, **kwargs):
        async for value in super().run(sandbox, **kwargs):
            if isinstance(value, RuntimeResult):
                value = value.model_copy(update={"input_ids": list(self.live_input_ids)})
            yield value


class RecoverableRuntime(Runtime):
    async def execution_status(self, sandbox, execution_id):
        return {"execution_id": execution_id, "state": "completed", "last_sequence": 2,
            "result": {"status": "completed", "native_thread_id": "native-recovered",
                "error_code": "", "error_detail": "", "input_ids": []}}

    async def resume(self, sandbox, execution_id, after_sequence):
        if after_sequence < 1:
            yield RuntimeEvent(kind=EventKind.TEXT_DELTA, payload={"text": "recovered"}, runtime_sequence=1)
        if after_sequence < 2:
            yield RuntimeResult(status="completed", native_thread_id="native-recovered", runtime_sequence=2)


class MissingExecutionRuntime(Runtime):
    async def execution_status(self, sandbox, execution_id): return None


class InteractionRuntime(Runtime):
    def __init__(self):
        self.release = asyncio.Event(); self.responses = []

    async def run(self, sandbox, **kwargs):
        yield RuntimeEvent(kind=EventKind.WAITING_USER, payload={"interaction_id":"native-question",
            "interaction_kind":"question", "prompt":"Choose a format", "questions":[{"id":"format"}]})
        await self.release.wait()
        yield RuntimeEvent(kind=EventKind.TEXT_DELTA, payload={"text":"continued"})
        yield RuntimeResult(status="completed", native_thread_id="native-interaction")

    async def respond_interaction(self, sandbox, interaction_id, response):
        self.responses.append((interaction_id, response)); self.release.set(); return True


class FailingInteractionRuntime(InteractionRuntime):
    async def respond_interaction(self, sandbox, interaction_id, response):
        raise httpx.ConnectError("runtime connection reset")


class UnknownInteractionRuntime(InteractionRuntime):
    async def respond_interaction(self,sandbox,interaction_id,response):return None


async def test_user_sandbox_control_blocks_turn_archive_and_delete(tmp_path):
    settings=Settings(data_root=tmp_path,database_url="sqlite+aiosqlite:///"+str(tmp_path/"control-block.db"),
        backend="fake",gateway_signing_key="k"*32,gateway_url="http://127.0.0.1:9")
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/"objects")
    backend=FakeSandboxBackend();pool=SandboxPool(backend,{h:"" for h in Harness},{h:0 for h in Harness})
    catalog=HarnessCatalog();broker=Broker(settings,store,objects,pool,Runtime(),catalog)
    try:
        owner="a"*64;profile=catalog.resolve("codex","gpt-5.6","standard")
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level="standard",title="Controlled"),profile,owner)
        await store.begin_sandbox_control(thread.id,owner,"sandbox-control",{
            "provider":"fake","sandbox_id":"sandbox-control","allocation_id":"control",
            "profile_key":"a"*63,"revision":"revision-1"},"nonce",
            now()+timedelta(hours=1))
        with pytest.raises(RuntimeError,match="sandbox_takeover_active"):
            await broker.submit(thread.id,TurnCreate(message="new",idempotency_key="blocked-turn"))
        with pytest.raises(RuntimeError,match="sandbox_takeover_active"):
            await broker.set_thread_archived(thread.id,owner,archived=True)
        with pytest.raises(RuntimeError,match="sandbox_takeover_active"):
            await broker.delete_thread(thread.id,owner)
    finally:
        await broker.close();await pool.close();await store.close()


async def test_terminal_turn_cannot_be_cancelled(tmp_path):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "cancel.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9")
    store = Store(settings.database_url); await store.initialize(); objects = ObjectStore(tmp_path / "objects")
    backend = FakeSandboxBackend(); pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    catalog = HarnessCatalog(); runtime=Runtime(); broker = Broker(settings, store, objects, pool, runtime, catalog)
    try:
        profile = catalog.resolve("codex", "gpt-5.6", "standard"); owner = "a" * 64
        thread = await store.create_thread(ThreadCreate(harness=Harness.CODEX, model=profile.model,
            reasoning_level="standard", title="Terminal"), profile, owner)
        turn, _, _ = await store.create_turn(thread.id,
            TurnCreate(message="done", idempotency_key="terminal-cancel-key"), profile, owner)
        await store.set_turn_state(turn.id, TurnState.COMPLETED)
        with pytest.raises(RuntimeError, match="already_terminal"):
            await broker.cancel(turn.id)
    finally:
        await broker.close(); await pool.close(); await store.close()


async def test_broker_pause_quiesces_and_checkpoints_primary_harness(tmp_path):
    settings = Settings(data_root=tmp_path,
        database_url="sqlite+aiosqlite:///" + str(tmp_path / "pause-primary.db"),
        backend="fake", gateway_signing_key="k" * 32,
        gateway_url="http://127.0.0.1:9", session_keepalive_seconds=0)
    store = Store(settings.database_url); await store.initialize()
    objects = ObjectStore(tmp_path / "objects"); backend = FakeSandboxBackend()
    pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    catalog = HarnessCatalog(); runtime = PausableRuntime()
    broker = Broker(settings, store, objects, pool, runtime, catalog)
    owner = "a" * 64
    try:
        profile = catalog.resolve("codex", "gpt-5.6", "standard")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CODEX,
            model=profile.model, reasoning_level="standard", title="Pause primary"),
            profile, owner)
        turn = await broker.submit(thread.id, TurnCreate(message="long task",
            idempotency_key="pause-primary-turn"))
        await asyncio.wait_for(runtime.started.wait(), 3)
        control = await broker.pause_thread(thread.id, owner)
        assert control.state.value == "PAUSING"
        for _ in range(300):
            current = await store.get_turn(turn.id)
            control = await store.get_thread_control(thread.id)
            if current.state == TurnState.PAUSED and control.state.value == "PAUSED":
                break
            await asyncio.sleep(.01)
        saved = await store.get_thread(thread.id)
        participant = await store.get_pause_participant(thread.id,
            "primary_harness", turn.id, control.generation)
        assert current.state == TurnState.PAUSED
        assert current.error_code == "paused"
        assert control.state.value == "PAUSED" and not control.degraded
        assert participant.checkpoint_ref == saved.checkpoint_ref
        assert saved.checkpoint_ref.startswith("sha256:")
        assert saved.native_thread_id == "native-pause"
        assert runtime.cancelled == 1 and not backend.items
    finally:
        await broker.close(); await pool.close(); await store.close()


async def test_request_only_broker_pause_reaches_remote_execution_owner(tmp_path):
    settings=Settings(data_root=tmp_path,database_url="sqlite+aiosqlite:///"+str(tmp_path/"remote-pause.db"),
        backend="fake",gateway_signing_key="k"*32,gateway_url="http://127.0.0.1:9",
        session_keepalive_seconds=0,turn_heartbeat_seconds=2,turn_lease_seconds=10)
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/"objects")
    backend=FakeSandboxBackend();pool=SandboxPool(backend,{h:"" for h in Harness},{h:0 for h in Harness})
    runtime=PausableRuntime();catalog=HarnessCatalog()
    worker=Broker(settings,store,objects,pool,runtime,catalog)
    requester=Broker(settings,store,objects,pool,runtime,catalog,execution_enabled=False)
    try:
        profile=catalog.resolve("codex","gpt-5.6","standard");owner="a"*64
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level="standard",title="Remote pause"),profile,owner)
        turn=await worker.submit(thread.id,TurnCreate(message="long",idempotency_key="remote-pause-turn"))
        await asyncio.wait_for(runtime.started.wait(),3)
        await requester.pause_thread(thread.id,owner)
        async with asyncio.timeout(7):
            while (await store.get_turn(turn.id)).state!=TurnState.PAUSED:
                await asyncio.sleep(.05)
        control=await store.get_thread_control(thread.id)
        assert control.state.value=="PAUSED" and runtime.cancelled==1
    finally:
        await requester.close();await worker.close();await pool.close();await store.close()


async def test_native_input_completion_receipt_survives_later_input_failure(tmp_path):
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'input-receipts.db'),
        backend='fake',gateway_signing_key='k'*32,gateway_url='http://127.0.0.1:9')
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    backend=FakeSandboxBackend();pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    catalog=HarnessCatalog();broker=Broker(settings,store,objects,pool,Runtime(),catalog);owner='a'*64
    try:
        profile=catalog.resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level='standard',title='Input receipts'),profile,owner)
        turn,_,_=await store.create_turn(thread.id,TurnCreate(message='start',
            idempotency_key='input-receipts-turn'),profile,owner)
        claim=await store.claim_turn(turn.id,broker.instance_id,30);broker.leases[turn.id]=claim.recovery_generation
        execution_id=turn.id+':'+turn.id
        await store.start_runtime_execution(turn.id,execution_id,broker.instance_id,claim.recovery_generation)
        first,_=await store.create_turn_input(turn.id,TurnInputCreate(message='first',
            idempotency_key='input-receipt-first'),owner)
        second,_=await store.create_turn_input(turn.id,TurnInputCreate(message='second',
            idempotency_key='input-receipt-second'),owner)
        await broker._record_runtime_event(thread.id,turn.id,RuntimeEvent(
            kind=EventKind.STEP_FINISHED,payload={'name':'Input completed',
                'input_completed':True,'input_ids':[first.id],'is_error':True},
            runtime_sequence=1),execution_id)
        assert (await store.get_turn_input(first.id)).status=='applied'
        await store.set_input_status(first.id,'failed',execution_id=execution_id,
            lease_owner=broker.instance_id,recovery_generation=claim.recovery_generation)
        await store.set_input_status(second.id,'failed',execution_id=execution_id,
            lease_owner=broker.instance_id,recovery_generation=claim.recovery_generation)
        assert (await store.get_turn_input(first.id)).status=='applied'
        assert (await store.get_turn_input(second.id)).status=='failed'
    finally:
        await broker.close();await pool.close();await store.close()


async def test_broker_restart_finishes_committed_pause_without_resuming_business_execution(tmp_path):
    settings = Settings(data_root=tmp_path,
        database_url="sqlite+aiosqlite:///" + str(tmp_path / "pause-restart.db"),
        backend="fake", gateway_signing_key="k" * 32,
        gateway_url="http://127.0.0.1:9", session_keepalive_seconds=0,
        recovery_scan_seconds=300)
    store = Store(settings.database_url); await store.initialize()
    objects = ObjectStore(tmp_path / "objects"); backend = FakeSandboxBackend()
    pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    catalog = HarnessCatalog(); runtime = PausableRuntime(); owner = "a" * 64
    profile = catalog.resolve("codex", "gpt-5.6", "standard")
    thread = await store.create_thread(ThreadCreate(harness=Harness.CODEX,
        model=profile.model, reasoning_level="standard", title="Pause restart"), profile, owner)
    turn, _, _ = await store.create_turn(thread.id, TurnCreate(message="long task",
        idempotency_key="pause-restart-turn"), profile, owner)
    claimed = await store.claim_turn(turn.id, "dead-broker", 30)
    execution_id = turn.id + ":" + turn.id
    await store.start_runtime_execution(turn.id, execution_id, "dead-broker",
        claimed.recovery_generation)
    sandbox = await backend.create(Harness.CODEX, "", {
        "sandbox-harness.io/turn": turn.id,
        "sandbox-harness.io/thread": thread.id,
        "sandbox-harness.io/harness": Harness.CODEX.value,
    }, {})
    await store.set_turn_state(turn.id, TurnState.RUNNING, sandbox_id=sandbox.id,
        sandbox_handle_json=sandbox_handle_json(sandbox),lease_owner="dead-broker",
        recovery_generation=claimed.recovery_generation)
    control = await store.request_thread_pause(thread.id, owner)
    await store.release_turn_lease(turn.id, "dead-broker", claimed.recovery_generation)
    broker = Broker(settings, store, objects, pool, runtime, catalog)
    try:
        await broker.start()
        for _ in range(300):
            current = await store.get_turn(turn.id)
            control = await store.get_thread_control(thread.id)
            if (current.state == TurnState.PAUSED and control.state.value == "PAUSED"
                    and turn.id not in broker.tasks and sandbox.id not in backend.items):
                break
            await asyncio.sleep(.01)
        assert current.state == TurnState.PAUSED
        assert control.generation == 1 and control.state.value == "PAUSED"
        assert runtime.cancelled == 1
        assert (await store.get_thread(thread.id)).native_thread_id == "native-pause"
        assert sandbox.id not in backend.items
    finally:
        await broker.close(); await pool.close(); await store.close()


async def test_broker_shutdown_does_not_cancel_pause_checkpoint_a_second_time(tmp_path):
    settings = Settings(data_root=tmp_path,
        database_url="sqlite+aiosqlite:///" + str(tmp_path / "pause-shutdown.db"),
        backend="fake", gateway_signing_key="k" * 32,
        gateway_url="http://127.0.0.1:9", session_keepalive_seconds=0)
    store = Store(settings.database_url); await store.initialize()
    objects = ObjectStore(tmp_path / "objects"); backend = FakeSandboxBackend()
    pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    catalog = HarnessCatalog(); runtime = SlowPauseRuntime(); owner = "a" * 64
    broker = Broker(settings, store, objects, pool, runtime, catalog)
    try:
        profile = catalog.resolve("codex", "gpt-5.6", "standard")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CODEX,
            model=profile.model, reasoning_level="standard", title="Pause shutdown"),
            profile, owner)
        turn = await broker.submit(thread.id, TurnCreate(message="long task",
            idempotency_key="pause-shutdown-turn"))
        await asyncio.wait_for(runtime.started.wait(), 3)
        await broker.pause_thread(thread.id, owner)
        await asyncio.wait_for(runtime.pause_started.wait(), 3)
        await broker.close()
        current = await store.get_turn(turn.id)
        control = await store.get_thread_control(thread.id)
        assert current.state == TurnState.PAUSED
        assert control.state.value == "PAUSED" and not control.degraded
        assert (await store.get_thread(thread.id)).native_thread_id == "native-pause"
    finally:
        await pool.close(); await store.close()


async def test_turn_heartbeat_renews_active_sandbox_expiration(tmp_path):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "heartbeat.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9",
        turn_heartbeat_seconds=2, turn_lease_seconds=10,sandbox_renew_interval_seconds=1)
    store = Store(settings.database_url); await store.initialize(); objects = ObjectStore(tmp_path / "objects")
    backend = FakeSandboxBackend(); pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    catalog = HarnessCatalog(); runtime=Runtime(); broker = Broker(settings, store, objects, pool, runtime, catalog)
    try:
        profile = catalog.resolve("codex", "gpt-5.6", "standard"); owner = "a" * 64
        thread = await store.create_thread(ThreadCreate(harness=Harness.CODEX, model=profile.model,
            reasoning_level="standard", title="Heartbeat"), profile, owner)
        turn, _, _ = await store.create_turn(thread.id,
            TurnCreate(message="long task", idempotency_key="heartbeat-turn-key"), profile, owner)
        claimed = await store.claim_turn(turn.id, broker.instance_id, settings.turn_lease_seconds)
        sandbox = await backend.create(Harness.CODEX, "", {"sandbox-harness.io/turn": turn.id}, {})
        sandbox.expires_at=now()+timedelta(seconds=1)
        broker.active_sandboxes[turn.id] = sandbox
        heartbeat = asyncio.create_task(broker._heartbeat(turn.id, claimed.recovery_generation))
        for _ in range(50):
            if backend.renewed:
                break
            await asyncio.sleep(0.1)
        heartbeat.cancel(); await asyncio.gather(heartbeat, return_exceptions=True)
        assert backend.renewed
    finally:
        await pool.close(); await store.close()


async def test_provider_renewal_does_not_block_turn_lease_or_overtake_cleanup():
    started=asyncio.Event();finish=asyncio.Event();lease_checks=[]
    backend=FakeSandboxBackend()
    sandbox=await backend.create(Harness.CODEX,"image")
    sandbox.expires_at=now()+timedelta(seconds=1)
    original=backend.renew
    async def delayed(value,*,force=False):
        started.set()
        await finish.wait()
        return await original(value,force=force)
    backend.renew=delayed
    async def renew_lease(*args):
        lease_checks.append(True)
        return True
    async def get_turn(*args):
        return SimpleNamespace(thread_id="thread",state=TurnState.RUNNING,cancel_requested=False)
    async def owns_lease(*args):return True
    async def pause_requested(*args):return False
    broker=object.__new__(Broker)
    broker.settings=Settings(backend="fake",turn_heartbeat_seconds=2,turn_lease_seconds=10,
        sandbox_renew_interval_seconds=1)
    broker.pool=SimpleNamespace(backend=backend)
    broker.store=SimpleNamespace(renew_turn_lease=renew_lease,get_turn=get_turn,
        owns_turn_lease=owns_lease,pause_requested_for_turn=pause_requested)
    broker.instance_id="worker";broker.tasks={};broker.reconciliation_tasks={}
    broker.cancellation_handlers=set();broker.active_sandboxes={"turn":sandbox}
    broker._provider_renew_locks={};broker._provider_renew_stopped=set()
    heartbeat=asyncio.create_task(broker._heartbeat("turn",1))
    try:
        await asyncio.wait_for(started.wait(),3)
        async def stop_provider_renewal():
            async with broker._provider_renew_locks["turn"]:
                broker._provider_renew_stopped.add("turn")
        stopping=asyncio.create_task(stop_provider_renewal())
        await asyncio.sleep(3.2)
        assert len(lease_checks)>=2
        assert not stopping.done()
        finish.set()
        await asyncio.wait_for(stopping,2)
    finally:
        finish.set()
        heartbeat.cancel()
        await asyncio.gather(heartbeat,return_exceptions=True)


async def test_turn_waits_for_retained_sandbox_deletion_before_reacquiring():
    calls=[]
    sandbox=object()
    async def acquire(**kwargs):
        calls.append("acquire")
        if calls.count("acquire")==1:
            raise RuntimeError("sandbox_retained_cleanup_claimed")
        return sandbox
    async def pending(owner_id,thread_id):
        return True
    async def current(turn_id):
        return SimpleNamespace(cancel_requested=False)
    async def window(turn_id):
        return now(), "allocating_sandbox"
    broker=object.__new__(Broker)
    broker.settings=Settings(backend="fake")
    broker.closing=False
    broker._pending_sandbox_acquisitions={}
    broker.pool=SimpleNamespace(ownership=SimpleNamespace(thread_cleanup_pending=pending),
        acquire=acquire)
    broker.store=SimpleNamespace(get_turn=current,turn_sandbox_allocation_window=window)
    async def phase(turn_id,value):
        calls.append(value)
    broker._environment_phase=phase
    turn=SimpleNamespace(id="turn",harness=Harness.CODEX,runtime_image_digest="")
    thread=SimpleNamespace(id="thread",owner_id="owner")
    assert await broker._acquire_for_turn(thread,turn,None) is sandbox
    assert calls==["acquire","retiring_sandbox","acquire","allocating_sandbox"]


async def test_broker_runs_harness_and_persists_transcript_checkpoint_and_artifact(tmp_path):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "broker.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9",
        session_keepalive_seconds=0)
    store = Store(settings.database_url); await store.initialize()
    objects = ObjectStore(tmp_path / "objects"); backend = FakeSandboxBackend()
    pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    catalog = HarnessCatalog(); runtime=Runtime(); broker = Broker(settings, store, objects, pool, runtime, catalog)
    try:
        profile = catalog.resolve("claude", "claude-4.6-sonnet", "deep")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CLAUDE, model=profile.model,
            reasoning_level="deep", title="Test"), profile, "a" * 64)
        object_ref,digest=objects.put(b"input-v1")
        source,_=await store.register_project_file(thread.id,path="assets/input.txt",source_type="upload",
            source_turn_id="",sha256=digest,size=8,mime="text/plain",object_ref=object_ref)
        turn = await broker.submit(thread.id, TurnCreate(message="make a file", idempotency_key="turn-key-1"))
        for _ in range(100):
            current = await store.get_turn(turn.id)
            if current.state in {TurnState.COMPLETED, TurnState.FAILED} and turn.id not in broker.tasks:
                break
            await asyncio.sleep(.02)
        assert current.state == TurnState.COMPLETED
        assert (await store.get_thread(thread.id)).checkpoint_ref.startswith("sha256:")
        assert [item.type.value for item in await store.items_after(thread.id)] == ["user_message", "agent_message", "tool", "artifact"]
        assert (await store.artifacts(turn.id))[0].path == "result.txt"
        files = await store.current_project_files(thread.id)
        assert [(item.path, item.source_type) for item in files] == [
            ("artifacts/result.txt", "artifact"),("assets/input.txt", "upload")]
        snapshot=await store.turn_project_files(turn.id)
        assert len(snapshot)==1 and snapshot[0].project_file_id==source.id and snapshot[0].version==1
        assert runtime.project_files==[("assets/input.txt",b"input-v1","text/plain")]
        assert not backend.items
    finally:
        await pool.close(); await store.close()


async def test_delivery_source_cleanup_follows_artifact_commit_and_precedes_checkpoint(tmp_path):
    class CleanupRuntime(Runtime):
        order=[]
        async def artifacts(self,sandbox,expected_batch_id):
            digest=hashlib.sha256(b'result').hexdigest()
            return [{'path':'result.txt','mime':'text/plain','size':6,'sha256':digest,
                'cleanup_source':{'source_path':'/workspace/project/work/result.txt',
                    'source_sha256':digest,'source_size':6}}]
        async def cleanup_artifact_source(self,sandbox,**kwargs):
            assert (await store.artifacts(turn.id))[0].sha256==kwargs['output_sha256']
            self.order.append('cleanup');return {'cleaned':True,'absent':False}
        async def checkpoint(self,sandbox,*,maximum):
            self.order.append('checkpoint');return await super().checkpoint(sandbox,maximum=maximum)
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(
        tmp_path/'cleanup-before-checkpoint.db'),backend='fake',gateway_signing_key='k'*32,
        gateway_url='http://127.0.0.1:9')
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    backend=FakeSandboxBackend();pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    runtime=CleanupRuntime();broker=Broker(settings,store,objects,pool,runtime,HarnessCatalog())
    try:
        profile=HarnessCatalog().resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            title='Cleanup ordering'),profile,'a'*64)
        turn,_,_=await store.create_turn(thread.id,TurnCreate(message='deliver',
            idempotency_key='cleanup-ordering'),profile,'a'*64)
        claim=await store.claim_turn(turn.id,broker.instance_id,30)
        broker.leases[turn.id]=claim.recovery_generation
        sandbox=await backend.create(Harness.CODEX,'',{'sandbox-harness.io/turn':turn.id},{})
        await broker._save_workspace(sandbox,thread.id,turn.id,'native-1')
        assert runtime.order==['cleanup','checkpoint']
        assert (await store.get_thread(thread.id)).checkpoint_ref
    finally:
        await broker.close();await pool.close();await store.close()


async def test_broker_persists_a_user_visible_item_for_terminal_failure(tmp_path):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "failed.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9", session_keepalive_seconds=0)
    store = Store(settings.database_url); await store.initialize()
    objects = ObjectStore(tmp_path / "objects"); backend = FakeSandboxBackend()
    pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    catalog = HarnessCatalog(); broker = Broker(settings, store, objects, pool, FailingRuntime(), catalog)
    try:
        profile = catalog.resolve("claude", "claude-4.6-sonnet", "standard")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CLAUDE, model=profile.model,
            reasoning_level="standard", title="Failure"), profile, "a" * 64)
        turn = await broker.submit(thread.id, TurnCreate(message="fail", idempotency_key="failed-turn-key"))
        for _ in range(100):
            current = await store.get_turn(turn.id)
            if current.state == TurnState.FAILED and turn.id not in broker.tasks:
                break
            await asyncio.sleep(.02)
        errors = [item for item in await store.items_after(thread.id) if item.type.value == "error"]
        assert current.state == TurnState.FAILED
        assert len(errors) == 1 and errors[0].status == "failed"
        assert "执行进程异常退出" in errors[0].summary
        artifacts = await store.artifacts(turn.id)
        assert artifacts and objects.get(artifacts[0].object_ref, maximum=100) == b"result"
        exported = [item for item in await store.items_after(thread.id) if item.type.value == "artifact"]
        assert exported[0].payload["partial"] is True
        assert (await store.get_thread(thread.id)).checkpoint_ref
    finally:
        await pool.close(); await store.close()


async def test_broker_rejects_switching_harness_inside_a_conversation(tmp_path):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "fixed.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9")
    store = Store(settings.database_url); await store.initialize(); objects = ObjectStore(tmp_path / "objects")
    backend = FakeSandboxBackend(); pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    catalog = HarnessCatalog(); broker = Broker(settings, store, objects, pool, Runtime(), catalog)
    try:
        profile = catalog.resolve("claude", "claude-4.6-sonnet", "standard")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CLAUDE, model=profile.model,
            reasoning_level="standard", title="Fixed"), profile, "a" * 64)
        try:
            await broker.submit(thread.id, TurnCreate(message="switch", idempotency_key="fixed-switch-key",
                harness=Harness.CODEX, model="gpt-5.6", reasoning_level="standard"))
        except ValueError as exc:
            assert "fixed" in str(exc)
        else:
            raise AssertionError("Harness switch was accepted")
    finally:
        await pool.close(); await store.close()


async def test_broker_drains_appended_inputs_in_same_sandbox_session(tmp_path):
    from sandbox_harness.common.contracts.domain import (Attachment)
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "append.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9", session_keepalive_seconds=0)
    store = Store(settings.database_url); await store.initialize(); objects = ObjectStore(tmp_path / "objects")
    backend = FakeSandboxBackend(); pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    class InspectingDeferredInput(AppendedInputRuntime):
        async def run(self,sandbox,**kwargs):
            if self.messages:
                inputs=await store.turn_input_artifacts(turn.id,owner)
                assert len(inputs)==1 and inputs[0]['project_path']=='inbox/deferred.png'
            async for value in super().run(sandbox,**kwargs):yield value
    runtime = InspectingDeferredInput();runtime.project_files=[]
    catalog = HarnessCatalog(); broker = Broker(settings, store, objects, pool, runtime, catalog)
    owner = "a" * 64
    try:
        profile = catalog.resolve("claude", "claude-4.6-sonnet", "standard")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CLAUDE, model=profile.model,
            reasoning_level="standard", title="Append"), profile, owner)
        turn = await broker.submit(thread.id, TurnCreate(message="first", idempotency_key="append-first-key"))
        for _ in range(100):
            if (await store.get_turn(turn.id)).state == TurnState.RUNNING:
                break
            await asyncio.sleep(.01)
        reference,digest=objects.put(b'deferred image')
        attachment=Attachment(name='deferred.png',object_ref=reference,sha256=digest,
            size=len(b'deferred image'),mime='image/png')
        appended, _ = await store.create_turn_input(turn.id,
            TurnInputCreate(message="second", idempotency_key="append-second-key",
                attachments=[attachment]), owner)
        runtime.release.set()
        for _ in range(200):
            current = await store.get_turn(turn.id)
            if current.state in {TurnState.COMPLETED, TurnState.FAILED} and turn.id not in broker.tasks:
                break
            await asyncio.sleep(.01)
        assert current.state == TurnState.COMPLETED
        assert runtime.messages == ["first", "second"]
        recorded = (await store.list_turn_inputs(turn.id))[0]
        assert recorded.status == "applied" and recorded.delivery_mode == "deferred_safe_point"
        assert len({item.sandbox_id for item in [current]}) == 1
    finally:
        await pool.close(); await store.close()


async def test_broker_delivers_live_input_and_marks_it_applied_at_turn_boundary(tmp_path):
    from sandbox_harness.common.contracts.domain import (Attachment)
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "live.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9", session_keepalive_seconds=0)
    store = Store(settings.database_url); await store.initialize(); objects = ObjectStore(tmp_path / "objects")
    backend = FakeSandboxBackend(); pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    class InspectingLiveInput(LiveInputRuntime):
        async def append_input(self,sandbox,**kwargs):
            inputs=await store.turn_input_artifacts(turn.id,owner)
            assert len(inputs)==1 and inputs[0]['project_path']=='inbox/replacement.png'
            assert inputs[0]['artifact'].sha256==attachment.sha256
            assert (await store.get_turn_input(kwargs['input_id'])).status=='pending'
            self.bound_artifact_id=inputs[0]['artifact'].id
            return await super().append_input(sandbox,**kwargs)
    runtime = InspectingLiveInput();runtime.project_files=[]
    catalog = HarnessCatalog(); broker = Broker(settings, store, objects, pool, runtime, catalog)
    owner = "a" * 64
    try:
        profile = catalog.resolve("claude", "claude-4.6-sonnet", "standard")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CLAUDE, model=profile.model,
            reasoning_level="standard", title="Live"), profile, owner)
        turn = await broker.submit(thread.id, TurnCreate(message="first", idempotency_key="live-first-key"))
        for _ in range(100):
            if (await store.get_turn(turn.id)).state == TurnState.RUNNING: break
            await asyncio.sleep(.01)
        reference,digest=objects.put(b'replacement image')
        attachment=Attachment(name='replacement.png',object_ref=reference,sha256=digest,
            size=len(b'replacement image'),mime='image/png')
        appended, _ = await store.create_turn_input(turn.id,
            TurnInputCreate(message="steer", idempotency_key="live-steer-key",
                attachments=[attachment]), owner)
        assert await broker.try_deliver_input(appended)
        for _ in range(200):
            current = await store.get_turn(turn.id)
            if current.state in {TurnState.COMPLETED, TurnState.FAILED} and turn.id not in broker.tasks: break
            await asyncio.sleep(.01)
        assert current.state == TurnState.COMPLETED and runtime.live_inputs == ["steer"]
        recorded = (await store.list_turn_inputs(turn.id))[0]
        assert recorded.status == "applied" and recorded.delivery_mode == "native_stream"
        inputs=await store.turn_input_artifacts(turn.id,owner)
        assert len(inputs)==1 and inputs[0]['artifact'].id==runtime.bound_artifact_id
    finally:
        runtime.release.set()
        await broker.close()
        await pool.close(); await store.close()


@pytest.mark.parametrize('recovery_mode',['journal','completed_receipt'])
async def test_broker_reattaches_expired_running_turn_and_replays_runtime_journal(tmp_path,recovery_mode):
    from sandbox_harness.common.catalog.profiles import (ProviderRelease)
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "recover.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9",
        session_keepalive_seconds=0, recovery_scan_seconds=300)
    store = Store(settings.database_url); await store.initialize(); objects = ObjectStore(tmp_path / "objects")
    class DurableIdBackend(FakeSandboxBackend):
        def __init__(self):super().__init__();self.get_calls=[]
        async def get(self,sandbox_id):self.get_calls.append(sandbox_id);return await super().get(sandbox_id)
        async def find(self,metadata):
            raise AssertionError("durable sandbox ID recovery must not query provider metadata")
    frozen_image="registry/runtime@sha256:"+"1"*64
    frozen_revision='immutable-release-before-restart'
    frozen_bundle="2"*64;frozen_code="3"*64
    frozen_resolver=SandboxProfileResolver(provider="fake",
        runtime_contract="sandbox-harness-runtime/v1",runtime_bundle_digest=frozen_bundle,
        runtime_code_bundle_digest=frozen_code)
    current_resolver=SandboxProfileResolver(provider="fake",
        runtime_contract="sandbox-harness-runtime/v1",runtime_bundle_digest="4"*64,
        runtime_code_bundle_digest="5"*64,releases={Harness.CLAUDE:ProviderRelease(
            ref=frozen_image,revision='different-current-release',artifact_digest='1'*64)})
    backend = DurableIdBackend(); pool = SandboxPool(backend,
        {h:frozen_image for h in Harness},{h:0 for h in Harness},profile_resolver=current_resolver)
    catalog = HarnessCatalog(); owner = "a" * 64
    profile = catalog.resolve("claude", "claude-4.6-sonnet", "standard")
    thread = await store.create_thread(ThreadCreate(harness=Harness.CLAUDE, model=profile.model,
        reasoning_level="standard", title="Recover"), profile, owner)
    turn, _, _ = await store.create_turn(thread.id,
        TurnCreate(message="survive restart", idempotency_key="recover-running-key"), profile, owner,
        runtime_image_digest=frozen_image,runtime_bundle_digest=frozen_bundle,
        runtime_code_bundle_digest=frozen_code)
    old = await store.claim_turn(turn.id, "dead-broker", 30)
    execution_id = turn.id + ":" + turn.id
    await store.start_runtime_execution(turn.id, execution_id, "dead-broker", old.recovery_generation)
    sandbox = await backend.create(SandboxCreateRequest(harness=Harness.CLAUDE,
        profile=frozen_resolver.resolve(Harness.CLAUDE,frozen_image,revision=frozen_revision),environment={},
        ttl_seconds=3600,allocation_id=turn.id))
    await store.set_turn_state(turn.id, TurnState.RUNNING, sandbox_id=sandbox.id,
        sandbox_handle_json=sandbox_handle_json(sandbox),lease_owner="dead-broker",
        recovery_generation=old.recovery_generation)
    persisted=await store.get_turn(turn.id)
    assert SandboxHandle.from_mapping(json.loads(persisted.sandbox_handle_json))==sandbox.handle
    appended,_=await store.create_turn_input(turn.id,
        TurnInputCreate(message='keep this completed input',idempotency_key='recovered-input-key'),owner)
    await store.set_input_status(appended.id,'delivered','native_stream',execution_id=execution_id,
        lease_owner='dead-broker',recovery_generation=old.recovery_generation)
    if recovery_mode=='completed_receipt':
        await store.update_runtime_sequence(turn.id,2,'dead-broker',old.recovery_generation)
    await store.release_turn_lease(turn.id, "dead-broker", old.recovery_generation)
    class InputReceiptRuntime(RecoverableRuntime):
        run_calls=0;resume_calls=0
        async def execution_status(self,sandbox,identity):
            value=await super().execution_status(sandbox,identity)
            value['result']['input_ids']=[appended.id]
            return value
        async def resume(self,sandbox,identity,after_sequence):
            self.resume_calls+=1
            assert identity==execution_id
            async for value in super().resume(sandbox,identity,after_sequence):
                yield (value.model_copy(update={'input_ids':[appended.id]})
                    if isinstance(value,RuntimeResult) else value)
        async def run(self,*args,**kwargs):
            self.run_calls+=1
            raise AssertionError('Recovery must not resubmit an accepted execution')
            yield
    runtime=InputReceiptRuntime()
    broker = Broker(settings, store, objects, pool, runtime, catalog)
    try:
        await broker.start()
        for _ in range(200):
            current = await store.get_turn(turn.id)
            if current.state in {TurnState.COMPLETED, TurnState.FAILED} and turn.id not in broker.tasks:
                break
            await asyncio.sleep(.01)
        assert current.state == TurnState.COMPLETED
        assert current.runtime_sequence == 2
        if recovery_mode=='journal':
            assert "recovered" in [item.summary for item in await store.items_after(thread.id)]
        assert (await store.get_turn_input(appended.id)).status=='applied'
        assert current.runtime_execution_id==execution_id and runtime.run_calls==0
        assert runtime.resume_calls==(1 if recovery_mode=='journal' else 0)
        assert any(event.payload.get("code") == "turn_runtime_reattached"
            for event in await store.events_after(turn.id, 0))
        assert backend.get_calls and {value.sandbox_id for value in backend.get_calls}=={sandbox.id}
        assert sandbox.id not in backend.items
    finally:
        await broker.close(); await pool.close(); await store.close()


async def test_recovery_waits_for_transient_runtime_health_then_reattaches(tmp_path):
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'health-recover.db'),
        backend='fake',gateway_signing_key='k'*32,gateway_url='http://127.0.0.1:9',
        session_keepalive_seconds=0,recovery_scan_seconds=300)
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    backend=FakeSandboxBackend();pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    catalog=HarnessCatalog();profile=catalog.resolve('codex','gpt-5.6','standard');owner='a'*64
    thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
        reasoning_level='standard',title='Health recovery'),profile,owner)
    turn,_,_=await store.create_turn(thread.id,TurnCreate(message='recover',
        idempotency_key='health-recover-turn'),profile,owner)
    old=await store.claim_turn(turn.id,'dead',30);execution_id=turn.id+':'+turn.id
    await store.start_runtime_execution(turn.id,execution_id,'dead',old.recovery_generation)
    sandbox=await backend.create(Harness.CODEX,'',{'sandbox-harness.io/turn':turn.id,
        'sandbox-harness.io/thread':thread.id,'sandbox-harness.io/harness':'codex'}, {})
    sandbox.health_state='unhealthy';sandbox.health_error='runtime_health_unavailable'
    await store.set_turn_state(turn.id,TurnState.RUNNING,sandbox_id=sandbox.id,
        sandbox_handle_json=sandbox_handle_json(sandbox),lease_owner='dead',
        recovery_generation=old.recovery_generation)
    await store.release_turn_lease(turn.id,'dead',old.recovery_generation)
    broker=Broker(settings,store,objects,pool,RecoverableRuntime(),catalog)
    try:
        await broker.reconcile()
        assert (await store.get_turn(turn.id)).state==TurnState.RUNNING
        assert sandbox.id in backend.items
        assert any(value.payload.get('code')=='turn_runtime_not_ready'
            for value in await store.events_after(turn.id,0))
        sandbox.health_state='ready';sandbox.health_error=''
        await broker.reconcile()
        for _ in range(200):
            current=await store.get_turn(turn.id)
            if current.state==TurnState.COMPLETED and turn.id not in broker.tasks:break
            await asyncio.sleep(.01)
        assert current.state==TurnState.COMPLETED and sandbox.id not in backend.items
    finally:await broker.close();await pool.close();await store.close()


async def test_reconciliation_lease_loss_cancels_stalled_external_work_before_takeover(tmp_path):
    from datetime import timedelta
    from sqlalchemy import update
    from test_support.legacy_store import (TurnRow)
    class Backend(FakeSandboxBackend):
        entered=asyncio.Event();calls=0;blocked_task=None;old_task_deleted=False
        async def get(self,sandbox_id):
            self.calls+=1
            if self.calls==1:
                self.blocked_task=asyncio.current_task();self.entered.set()
                await asyncio.Event().wait()
            return await super().get(sandbox_id)
        async def delete(self,sandbox):
            if asyncio.current_task() is self.blocked_task:self.old_task_deleted=True
            await super().delete(sandbox)
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'reconcile-fence.db'),
        backend='fake',gateway_signing_key='k'*32,gateway_url='http://127.0.0.1:9',
        session_keepalive_seconds=0,recovery_scan_seconds=300).model_copy(
            update={'turn_heartbeat_seconds':.02,'turn_lease_seconds':1})
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    backend=Backend();old_pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    new_pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    catalog=HarnessCatalog();profile=catalog.resolve('codex','gpt-5.6','standard');owner='a'*64
    thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
        reasoning_level='standard',title='Reconcile fence'),profile,owner)
    turn,_,_=await store.create_turn(thread.id,TurnCreate(message='recover',
        idempotency_key='reconcile-fence-turn'),profile,owner)
    seed_claim=await store.claim_turn(turn.id,'dead',1);execution_id=turn.id+':'+turn.id
    await store.start_runtime_execution(turn.id,execution_id,'dead',seed_claim.recovery_generation)
    sandbox=await backend.create(Harness.CODEX,'',{'sandbox-harness.io/turn':turn.id,
        'sandbox-harness.io/thread':thread.id,'sandbox-harness.io/harness':'codex'}, {})
    await store.set_turn_state(turn.id,TurnState.RUNNING,sandbox_id=sandbox.id,
        sandbox_handle_json=sandbox_handle_json(sandbox),lease_owner='dead',
        recovery_generation=seed_claim.recovery_generation)
    await store.release_turn_lease(turn.id,'dead',seed_claim.recovery_generation)
    old=Broker(settings,store,objects,old_pool,RecoverableRuntime(),catalog)
    new=Broker(settings,store,objects,new_pool,RecoverableRuntime(),catalog)
    try:
        stalled=asyncio.create_task(old.reconcile());await backend.entered.wait()
        async with store.connections.begin() as db:
            await db.execute(update(TurnRow).where(TurnRow.id==turn.id).values(
                lease_expires_at=now()-timedelta(seconds=1)))
        await new.reconcile();await asyncio.wait_for(stalled,2)
        for _ in range(200):
            current=await store.get_turn(turn.id)
            if current.state==TurnState.COMPLETED and turn.id not in new.tasks:break
            await asyncio.sleep(.01)
        assert current.state==TurnState.COMPLETED
        assert not backend.old_task_deleted
        assert sandbox.id not in backend.items
        assert turn.id not in old.reconciliation_tasks and turn.id not in old.leases
    finally:
        await old.close();await new.close();await old_pool.close();await new_pool.close();await store.close()


async def test_graceful_shutdown_releases_stalled_reconciliation_lease_immediately(tmp_path):
    class Backend(FakeSandboxBackend):
        entered=asyncio.Event();calls=0
        async def get(self,sandbox_id):
            self.calls+=1
            if self.calls==1:self.entered.set();await asyncio.Event().wait()
            return await super().get(sandbox_id)
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'reconcile-shutdown.db'),
        backend='fake',gateway_signing_key='k'*32,gateway_url='http://127.0.0.1:9',
        session_keepalive_seconds=0,recovery_scan_seconds=300,turn_lease_seconds=30)
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    backend=Backend();old_pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    new_pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    catalog=HarnessCatalog();profile=catalog.resolve('codex','gpt-5.6','standard');owner='a'*64
    thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
        reasoning_level='standard',title='Reconcile shutdown'),profile,owner)
    turn,_,_=await store.create_turn(thread.id,TurnCreate(message='recover',
        idempotency_key='reconcile-shutdown-turn'),profile,owner)
    seed_claim=await store.claim_turn(turn.id,'dead',30);execution_id=turn.id+':'+turn.id
    await store.start_runtime_execution(turn.id,execution_id,'dead',seed_claim.recovery_generation)
    sandbox=await backend.create(Harness.CODEX,'',{'sandbox-harness.io/turn':turn.id,
        'sandbox-harness.io/thread':thread.id,'sandbox-harness.io/harness':'codex'}, {})
    await store.set_turn_state(turn.id,TurnState.RUNNING,sandbox_id=sandbox.id,
        sandbox_handle_json=sandbox_handle_json(sandbox),lease_owner='dead',
        recovery_generation=seed_claim.recovery_generation)
    await store.release_turn_lease(turn.id,'dead',seed_claim.recovery_generation)
    old=Broker(settings,store,objects,old_pool,RecoverableRuntime(),catalog)
    new=Broker(settings,store,objects,new_pool,RecoverableRuntime(),catalog)
    try:
        stalled=asyncio.create_task(old.reconcile());await backend.entered.wait()
        await old.close();await asyncio.wait_for(stalled,1)
        released=await store.get_turn(turn.id)
        assert released.lease_owner=='' and released.lease_expires_at is None
        await new.reconcile()
        for _ in range(200):
            current=await store.get_turn(turn.id)
            if current.state==TurnState.COMPLETED and turn.id not in new.tasks:break
            await asyncio.sleep(.01)
        assert current.state==TurnState.COMPLETED and sandbox.id not in backend.items
    finally:
        await old.close();await new.close();await old_pool.close();await new_pool.close();await store.close()


async def test_primary_execution_failure_survives_cleanup_failure_and_saves_partial_workspace(tmp_path, monkeypatch):
    settings = Settings(data_root=tmp_path,
        database_url="sqlite+aiosqlite:///" + str(tmp_path / "primary-failure.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9",
        session_keepalive_seconds=0)
    store = Store(settings.database_url); await store.initialize()
    objects = ObjectStore(tmp_path / "objects"); backend = FakeSandboxBackend()
    pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    catalog = HarnessCatalog(); broker = Broker(settings, store, objects, pool, InterruptedRuntime(), catalog)
    original_delete = backend.delete

    async def fail_delete(sandbox):
        raise ConnectionError("sandbox control plane unavailable")

    monkeypatch.setattr(backend, "delete", fail_delete)
    try:
        profile = catalog.resolve("codex", "gpt-5.6", "standard")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CODEX, model=profile.model,
            reasoning_level="standard", title="Preserve primary failure"), profile, "a" * 64)
        turn = await broker.submit(thread.id,
            TurnCreate(message="run", idempotency_key="primary-failure-turn"))
        for _ in range(200):
            current = await store.get_turn(turn.id)
            if current.state == TurnState.CLEANING and turn.id not in broker.tasks:
                break
            await asyncio.sleep(.02)
        events = await store.events_after(turn.id, 0)
        assert current.pending_final_state==TurnState.FAILED.value
        assert current.error_code == "RuntimeStreamInterrupted"
        assert any(event.payload.get("code") == "cleanup_pending" for event in events)
        assert not any(event.payload.get("code") == "cleanup_failed" for event in events)
        assert (await store.get_thread(thread.id)).checkpoint_ref
        assert (await store.artifacts(turn.id))[0].path == "result.txt"
        monkeypatch.setattr(backend, "delete", original_delete)
        await pool.retry_deletions();await broker.reconcile()
        current=await store.get_turn(turn.id)
        errors = [item for item in await store.items_after(thread.id) if item.type.value == "error"]
        assert current.state==TurnState.FAILED and current.error_code=="RuntimeStreamInterrupted"
        assert len(errors)==1 and "连接中断" in errors[0].summary
    finally:
        monkeypatch.setattr(backend, "delete", original_delete)
        await pool.retry_deletions()
        await broker.close(); await pool.close(); await store.close()


async def test_restore_failure_never_replaces_last_good_checkpoint(tmp_path):
    class RestoreFailureRuntime(Runtime):
        def __init__(self):super().__init__();self.checkpoint_calls=0
        async def restore(self,sandbox,archive,*,size):
            raise httpx.ReadError('controlled restore disconnect',
                request=httpx.Request('PUT','http://runtime/v1/checkpoint'))
        async def checkpoint(self,sandbox,*,maximum):
            self.checkpoint_calls+=1
            return await super().checkpoint(sandbox,maximum=maximum)

    settings=Settings(data_root=tmp_path,
        database_url='sqlite+aiosqlite:///'+str(tmp_path/'restore-failure.db'),
        backend='fake',gateway_signing_key='k'*32,gateway_url='http://127.0.0.1:9',
        session_keepalive_seconds=0)
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    old_ref,_=objects.put(b'last-good-checkpoint');backend=FakeSandboxBackend()
    pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    runtime=RestoreFailureRuntime();catalog=HarnessCatalog();broker=Broker(
        settings,store,objects,pool,runtime,catalog);owner='a'*64
    try:
        profile=catalog.resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level='standard',title='Restore failure'),profile,owner)
        await store.update_thread_checkpoint(thread.id,old_ref,'native-good')
        turn=await broker.submit(thread.id,TurnCreate(message='continue',
            idempotency_key='restore-failure-turn'))
        for _ in range(300):
            current=await store.get_turn(turn.id)
            if current.state==TurnState.FAILED and turn.id not in broker.tasks:break
            await asyncio.sleep(.01)
        saved=await store.get_thread(thread.id)
        assert current.state==TurnState.FAILED
        assert current.error_code=='sandbox_workspace_restore_unavailable'
        assert saved.checkpoint_ref==old_ref and saved.native_thread_id=='native-good'
        assert runtime.checkpoint_calls==0
    finally:
        await broker.close();await pool.close();await store.close()


async def test_invalid_checkpoint_rolls_back_without_starting_harness(tmp_path):
    class InvalidRestoreRuntime(Runtime):
        started=0
        async def restore(self,sandbox,archive,*,size):
            request=httpx.Request('PUT','http://runtime/v1/checkpoint')
            raise httpx.HTTPStatusError('invalid checkpoint',request=request,
                response=httpx.Response(400,request=request))
        async def run(self,*args,**kwargs):
            self.started+=1
            yield RuntimeResult(status='completed',native_thread_id='unexpected')

    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(
        tmp_path/'checkpoint-rollback.db'),backend='fake',gateway_signing_key='k'*32,
        gateway_url='http://127.0.0.1:9',session_keepalive_seconds=0)
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    backend=FakeSandboxBackend();pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    runtime=InvalidRestoreRuntime();catalog=HarnessCatalog();broker=Broker(
        settings,store,objects,pool,runtime,catalog);owner='a'*64
    try:
        profile=catalog.resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level='standard',title='Rollback invalid'),profile,owner)
        first,_=objects.put(b'first');second,_=objects.put(b'second')
        await store.update_thread_checkpoint(thread.id,first,'native-1')
        await store.update_thread_checkpoint(thread.id,second,'native-2')
        turn=await broker.submit(thread.id,TurnCreate(message='continue',
            idempotency_key='rollback-invalid-turn'))
        for _ in range(300):
            current=await store.get_turn(turn.id)
            if current.state==TurnState.FAILED and turn.id not in broker.tasks:break
            await asyncio.sleep(.01)
        saved=await store.get_thread(thread.id);versions=await store.list_checkpoint_versions(thread.id)
        assert current.error_code=='checkpoint_version_rolled_back' and runtime.started==0
        assert saved.checkpoint_ref==first and saved.native_thread_id=='native-1'
        assert next(row for row in versions if row['object_ref']==first)['state']=='ACTIVE'
        assert next(row for row in versions if row['object_ref']==second)['state']=='INVALID'
    finally:await broker.close();await pool.close();await store.close()


async def test_unaccepted_native_resume_failure_rolls_back_without_partial_save(tmp_path):
    class NativeFailureRuntime(Runtime):
        checkpoint_calls=0
        async def run(self,*args,**kwargs):
            yield RuntimeResult(status='failed',error_code='native_session_unavailable',
                error_detail='private',input_ids=[])
        async def checkpoint(self,*args,**kwargs):
            self.checkpoint_calls+=1
            return await super().checkpoint(*args,**kwargs)

    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(
        tmp_path/'native-rollback.db'),backend='fake',gateway_signing_key='k'*32,
        gateway_url='http://127.0.0.1:9',session_keepalive_seconds=0)
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    backend=FakeSandboxBackend();pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    runtime=NativeFailureRuntime();catalog=HarnessCatalog();broker=Broker(
        settings,store,objects,pool,runtime,catalog);owner='a'*64
    try:
        profile=catalog.resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level='standard',title='Rollback native'),profile,owner)
        first,_=objects.put(b'first');second,_=objects.put(b'second')
        await store.update_thread_checkpoint(thread.id,first,'native-1')
        await store.update_thread_checkpoint(thread.id,second,'native-2')
        turn=await broker.submit(thread.id,TurnCreate(message='continue',
            idempotency_key='rollback-native-turn'))
        for _ in range(300):
            current=await store.get_turn(turn.id)
            if current.state==TurnState.FAILED and turn.id not in broker.tasks:break
            await asyncio.sleep(.01)
        saved=await store.get_thread(thread.id)
        assert current.error_code=='checkpoint_version_rolled_back'
        assert saved.checkpoint_ref==first and saved.native_thread_id=='native-1'
        assert runtime.checkpoint_calls==0
    finally:await broker.close();await pool.close();await store.close()


async def test_success_cleanup_failure_keeps_durable_completed_intent_until_recovery(tmp_path,monkeypatch):
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'success-cleanup.db'),
        backend='fake',gateway_signing_key='k'*32,gateway_url='http://127.0.0.1:9',
        session_keepalive_seconds=0)
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    backend=FakeSandboxBackend();pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    broker=Broker(settings,store,objects,pool,Runtime(),HarnessCatalog());original=backend.delete
    async def fail_delete(sandbox):raise ConnectionError('delete unavailable')
    monkeypatch.setattr(backend,'delete',fail_delete)
    try:
        profile=HarnessCatalog().resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level='standard',title='Success cleanup'),profile,'a'*64)
        turn=await broker.submit(thread.id,TurnCreate(message='complete',
            idempotency_key='success-cleanup-turn'))
        for _ in range(200):
            current=await store.get_turn(turn.id)
            if current.state==TurnState.CLEANING and turn.id not in broker.tasks:break
            await asyncio.sleep(.01)
        assert current.pending_final_state==TurnState.COMPLETED.value
        assert any(value.payload.get('code')=='cleanup_pending'
            for value in await store.events_after(turn.id,0))
        monkeypatch.setattr(backend,'delete',original)
        await pool.retry_deletions();await broker.reconcile();current=await store.get_turn(turn.id)
        assert current.state==TurnState.COMPLETED and current.error_code==''
    finally:
        monkeypatch.setattr(backend,'delete',original)
        await broker.close();await pool.close();await store.close()


@pytest.mark.parametrize("lost_response", [True, False])
async def test_primary_allocation_deadline_stops_before_runtime_and_preserves_ownership(
        tmp_path, lost_response):
    from sqlalchemy import update
    from sandbox_harness.common.db.core import CoreRepository
    from sandbox_harness.common.db.models import EventRow, TurnRow
    from sandbox_harness.common.db.ownership_models import SandboxOwnershipRow
    from sandbox_harness.common.sandbox.ownership_cleanup import OwnershipCleanup

    class Backend(FakeSandboxBackend):
        creates = 0
        fail_inventory = False

        async def create(self, request):
            self.creates += 1
            if lost_response:
                raise SandboxCreateOutcomeUnknown("lost reply", provider=self.provider)
            await asyncio.Event().wait()

        async def reconcile_create(self, scope, allocation_id):
            if self.fail_inventory:
                raise SandboxProviderUnavailable("inventory offline", provider=self.provider)
            return await super().reconcile_create(scope, allocation_id)

    settings = Settings(data_root=tmp_path, backend="fake", gateway_signing_key="k"*32,
        primary_sandbox_allocation_timeout_seconds=120 if lost_response else 1)
    backend = Backend()
    core = CoreRepository("sqlite+aiosqlite:///" + str(tmp_path / "allocation.db"),
        namespace=backend.namespace)
    await core.initialize()
    catalog = HarnessCatalog()
    pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness},
        ownership=core.ownership)
    broker = Broker(settings, core, ObjectStore(tmp_path / "objects"), pool, Runtime(), catalog)
    try:
        profile = catalog.resolve("codex", "gpt-5.6", "standard")
        thread = await core.create_thread(ThreadCreate(harness=Harness.CODEX, model=profile.model),
            profile, "owner")
        turn = await broker.submit(thread.id, TurnCreate(message="start", idempotency_key="allocation"))
        if lost_response:
            async with asyncio.timeout(4):
                while (await core.latest_turn_environment_phases([turn.id])).get(turn.id, {}).get(
                        "environment_phase") != "reconciling_sandbox":
                    await asyncio.sleep(.01)
            assert (await core.get_turn(turn.id)).state == TurnState.RESTORING
            await broker.close()
            async with core.transaction() as db:
                await db.execute(update(EventRow).where(EventRow.turn_id == turn.id)
                    .values(created_at=now() - timedelta(seconds=121)))
            broker = Broker(settings, core, ObjectStore(tmp_path / "objects"), pool, Runtime(), catalog)
            await broker.reconcile()
        await asyncio.wait_for(broker.tasks[turn.id], 4)
        current = await core.get_turn(turn.id)
        assert current.state == TurnState.FAILED
        assert current.error_code == "sandbox_allocation_reconciliation_timeout"
        assert not current.runtime_execution_id and backend.creates == 1
        assert not (await core.get_thread(thread.id)).active_turn_id
        errors = [item for item in await core.items_after(thread.id) if item.type.value == "error"]
        assert len(errors) == 1
        assert "沙箱创建结果仍在核对" in errors[0].summary
        assert "新建会话" in errors[0].summary

        identity = core.ownership.identity(backend.provider, turn.id)
        assert (await core.ownership.get(identity))["state"] == "DELETE_PENDING"
        cleanup = OwnershipCleanup(core.ownership, backend, pool)
        backend.fail_inventory = False
        assert await cleanup.run_retained_once() == {"released": 0, "pending": 1}
        async with core.transaction() as db:
            await db.execute(update(TurnRow).where(TurnRow.id == turn.id)
                .values(updated_at=now() - timedelta(days=2)))
            await db.execute(update(SandboxOwnershipRow).where(SandboxOwnershipRow.id == identity)
                .values(next_attempt_at=None, created_at=now() - timedelta(days=2)))
        backend.fail_inventory = True
        assert await cleanup.run_retained_once() == {"released": 0, "pending": 1}
        async with core.transaction() as db:
            await db.execute(update(SandboxOwnershipRow).where(SandboxOwnershipRow.id == identity)
                .values(next_attempt_at=None))
        backend.fail_inventory = False
        assert await cleanup.run_retained_once() == {"released": 1, "pending": 0}
        assert (await core.ownership.get(identity))["state"] == "RELEASED"
    finally:
        await broker.close()
        await pool.close()
        await core.close()


async def test_cleanup_retry_retires_stale_same_pool_attachment_and_releases_capacity(tmp_path):
    class Backend(FakeSandboxBackend):
        failed=False;fail_id=''
        async def delete(self,sandbox):
            if sandbox.id==self.fail_id and not self.failed:
                self.failed=True;raise RuntimeError('first duplicate delete failed')
            await super().delete(sandbox)
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'cleanup-capacity.db'),
        backend='fake',gateway_signing_key='k'*32,gateway_url='http://127.0.0.1:9',
        session_keepalive_seconds=0,recovery_scan_seconds=300)
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    backend=Backend();pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness},max_sandboxes=1)
    catalog=HarnessCatalog();profile=catalog.resolve('codex','gpt-5.6','standard');owner='a'*64
    thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
        reasoning_level='standard',title='Cleanup capacity'),profile,owner)
    turn,_,_=await store.create_turn(thread.id,TurnCreate(message='done',
        idempotency_key='cleanup-capacity-turn'),profile,owner)
    main=await pool.acquire(thread_id=thread.id,turn_id=turn.id,harness=Harness.CODEX,environment={})
    claim=await store.claim_turn(turn.id,'dead',30)
    await store.set_turn_state(turn.id,TurnState.STARTING,sandbox_id=main.id,
        sandbox_handle_json=sandbox_handle_json(main),lease_owner='dead',
        recovery_generation=claim.recovery_generation)
    await store.begin_turn_cleanup(turn.id,TurnState.COMPLETED,error_code='',error_detail='',
        owner='dead',generation=claim.recovery_generation)
    await store.release_turn_lease(turn.id,'dead',claim.recovery_generation)
    backend.fail_id=main.id
    broker=Broker(settings,store,objects,pool,Runtime(),catalog)
    try:
        await broker.reconcile()
        assert (await store.get_turn(turn.id)).state==TurnState.CLEANING
        assert main.id in await pool.managed_sandbox_ids()
        await broker.reconcile()
        assert (await store.get_turn(turn.id)).state==TurnState.COMPLETED
        assert not backend.items and not await pool.managed_sandbox_ids()
        replacement=await asyncio.wait_for(pool.acquire(thread_id='other',turn_id='other',
            harness=Harness.CODEX,environment={}),1)
        await pool.release(replacement,keep_attached=False)
    finally:await broker.close();await pool.close();await store.close()


async def test_broker_does_not_replay_turn_when_runtime_execution_is_lost(tmp_path):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "lost.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9", recovery_scan_seconds=300)
    store = Store(settings.database_url); await store.initialize(); objects = ObjectStore(tmp_path / "objects")
    backend = FakeSandboxBackend(); pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    catalog = HarnessCatalog(); owner = "a" * 64
    profile = catalog.resolve("claude", "claude-4.6-sonnet", "standard")
    thread = await store.create_thread(ThreadCreate(harness=Harness.CLAUDE, model=profile.model,
        reasoning_level="standard", title="Lost"), profile, owner)
    turn, _, _ = await store.create_turn(thread.id,
        TurnCreate(message="must not replay", idempotency_key="lost-runtime-key"), profile, owner)
    old = await store.claim_turn(turn.id, "dead", 30)
    await store.start_runtime_execution(turn.id, turn.id + ":initial", "dead", old.recovery_generation)
    sandbox = await backend.create(Harness.CLAUDE, "", {"sandbox-harness.io/turn":turn.id,
        "sandbox-harness.io/thread":thread.id, "sandbox-harness.io/harness":"claude"}, {})
    await store.set_turn_state(turn.id, TurnState.RUNNING, sandbox_id=sandbox.id,
        sandbox_handle_json=sandbox_handle_json(sandbox),lease_owner="dead",
        recovery_generation=old.recovery_generation)
    await store.release_turn_lease(turn.id, "dead", old.recovery_generation)
    broker = Broker(settings, store, objects, pool, MissingExecutionRuntime(), catalog)
    try:
        await broker.start(); current = await store.get_turn(turn.id)
        assert current.state == TurnState.FAILED
        assert current.error_code == "turn_interrupted_during_harness_execution"
        assert sandbox.id not in backend.items
    finally:
        await broker.close(); await pool.close(); await store.close()


async def test_broker_finishes_cleanup_after_sandbox_was_deleted_by_previous_process(tmp_path):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "cleanup.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9",
        recovery_scan_seconds=300)
    store = Store(settings.database_url); await store.initialize(); objects = ObjectStore(tmp_path / "objects")
    backend = FakeSandboxBackend(); pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    catalog = HarnessCatalog(); owner = "a" * 64
    profile = catalog.resolve("claude", "claude-4.6-sonnet", "standard")
    thread = await store.create_thread(ThreadCreate(harness=Harness.CLAUDE, model=profile.model,
        reasoning_level="standard", title="Cleanup"), profile, owner)
    turn, _, _ = await store.create_turn(thread.id,
        TurnCreate(message="finish cleanup", idempotency_key="cleanup-recovery-key"), profile, owner)
    old = await store.claim_turn(turn.id, "dead-broker", 30)
    await store.begin_turn_cleanup(turn.id, TurnState.COMPLETED, error_code="", error_detail="",
        owner="dead-broker", generation=old.recovery_generation)
    await store.release_turn_lease(turn.id, "dead-broker", old.recovery_generation)
    broker = Broker(settings, store, objects, pool, RecoverableRuntime(), catalog)
    try:
        await broker.start()
        current = await store.get_turn(turn.id)
        assert current.state == TurnState.COMPLETED and current.pending_final_state == ""
        assert any(event.payload.get("code") == "turn_cleanup_recovered"
            for event in await store.events_after(turn.id, 0))
    finally:
        await broker.close(); await pool.close(); await store.close()


async def test_broker_persists_native_question_and_resumes_the_same_runtime(tmp_path):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "interaction.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9",
        session_keepalive_seconds=0)
    store = Store(settings.database_url); await store.initialize(); objects = ObjectStore(tmp_path / "objects")
    backend = FakeSandboxBackend(); pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    runtime = InteractionRuntime(); catalog = HarnessCatalog(); broker = Broker(settings, store, objects, pool, runtime, catalog)
    owner = "a" * 64
    try:
        profile = catalog.resolve("claude", "claude-4.6-sonnet", "standard")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CLAUDE, model=profile.model,
            reasoning_level="standard", title="Interaction"), profile, owner)
        turn = await broker.submit(thread.id, TurnCreate(message="ask", idempotency_key="interaction-turn-key"))
        for _ in range(100):
            if (await store.get_turn(turn.id)).state == TurnState.AWAITING_USER:
                break
            await asyncio.sleep(.01)
        interactions = await store.list_interactions(thread.id, owner)
        assert len(interactions) == 1 and interactions[0].status == "pending"
        response = InteractionResponse(idempotency_key="interaction-response-key",
            action="answer", answers={"format":"mp4"})
        resolved = await broker.respond_interaction(interactions[0].id, owner, response)
        repeated = await broker.respond_interaction(interactions[0].id, owner, response)
        assert resolved.status == repeated.status == "responded"
        for _ in range(200):
            current = await store.get_turn(turn.id)
            if current.state in {TurnState.COMPLETED, TurnState.FAILED} and turn.id not in broker.tasks:
                break
            await asyncio.sleep(.01)
        assert current.state == TurnState.COMPLETED
        assert runtime.responses == [("native-question", {"action":"answer", "answers":{"format":"mp4"}})]
        approval = next(item for item in await store.items_after(thread.id) if item.type.value == "approval")
        assert approval.status == "completed" and approval.payload["response"]["answers"]["format"] == "mp4"
    finally:
        await broker.close(); await pool.close(); await store.close()


async def test_interaction_transport_failure_is_retryable_and_returns_domain_error(tmp_path):
    settings = Settings(data_root=tmp_path,
        database_url="sqlite+aiosqlite:///" + str(tmp_path / "interaction-failure.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9",
        session_keepalive_seconds=0)
    store = Store(settings.database_url); await store.initialize(); objects = ObjectStore(tmp_path / "objects")
    backend = FakeSandboxBackend(); pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    runtime = FailingInteractionRuntime(); catalog = HarnessCatalog()
    broker = Broker(settings, store, objects, pool, runtime, catalog)
    owner = "a" * 64
    try:
        profile = catalog.resolve("claude", "claude-4.6-sonnet", "standard")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CLAUDE, model=profile.model,
            reasoning_level="standard", title="Interaction failure"), profile, owner)
        turn = await broker.submit(thread.id,
            TurnCreate(message="ask", idempotency_key="interaction-failure-turn"))
        for _ in range(100):
            if (await store.get_turn(turn.id)).state == TurnState.AWAITING_USER:
                break
            await asyncio.sleep(.01)
        interaction = (await store.list_interactions(thread.id, owner))[0]
        response = InteractionResponse(idempotency_key="interaction-failure-response",
            action="answer", answers={"format":"mp4"})
        with pytest.raises(RuntimeError, match="interaction_delivery_failed"):
            await broker.respond_interaction(interaction.id, owner, response)
        current = (await store.list_interactions(thread.id, owner))[0]
        assert current.status == "pending" and current.response_key == ""
    finally:
        runtime.release.set()
        await broker.close(); await pool.close(); await store.close()


async def test_interaction_unknown_delivery_never_returns_to_pending_or_false_responded(tmp_path):
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'interaction-unknown.db'),
        backend='fake',gateway_signing_key='k'*32,gateway_url='http://127.0.0.1:9',
        session_keepalive_seconds=0)
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    backend=FakeSandboxBackend();pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    runtime=UnknownInteractionRuntime();catalog=HarnessCatalog();broker=Broker(
        settings,store,objects,pool,runtime,catalog);owner='a'*64
    try:
        profile=catalog.resolve('claude','claude-4.6-sonnet','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CLAUDE,model=profile.model,
            reasoning_level='standard',title='Interaction unknown'),profile,owner)
        turn=await broker.submit(thread.id,TurnCreate(message='ask',
            idempotency_key='interaction-unknown-turn'))
        for _ in range(100):
            if (await store.get_turn(turn.id)).state==TurnState.AWAITING_USER:break
            await asyncio.sleep(.01)
        interaction=(await store.list_interactions(thread.id,owner))[0]
        response=InteractionResponse(idempotency_key='interaction-unknown-response',
            action='answer',answers={'format':'mp4'})
        with pytest.raises(RuntimeError,match='interaction_delivery_unknown'):
            await broker.respond_interaction(interaction.id,owner,response)
        current=(await store.list_interactions(thread.id,owner))[0]
        assert current.status=='responding'
        assert current.response_key=='interaction-unknown-response'
        assert current.response['answers']['format']=='mp4'
        approval=next(item for item in await store.items_after(thread.id)
            if item.type.value=='approval')
        assert approval.status=='in_progress' and 'response' not in approval.payload
        execution_id=(await store.get_turn(turn.id)).runtime_execution_id
        await broker._record_runtime_event(thread.id,turn.id,RuntimeEvent(
            kind=EventKind.STEP_FINISHED,payload={"name":"Interaction applied",
                "interaction_applied":True,
                "interaction_id":interaction.runtime_interaction_id},runtime_sequence=999),
            execution_id)
        reconciled=(await store.list_interactions(thread.id,owner))[0]
        assert reconciled.status=='responded'
        approval=next(item for item in await store.items_after(thread.id)
            if item.type.value=='approval')
        assert approval.status=='completed' and approval.payload['response']['answers']['format']=='mp4'
    finally:
        runtime.release.set();await broker.close();await pool.close();await store.close()


async def test_stale_broker_cleanup_does_not_publish_a_false_failure(tmp_path, monkeypatch):
    settings = Settings(data_root=tmp_path,
        database_url="sqlite+aiosqlite:///" + str(tmp_path / "stale-cleanup.db"),
        backend="fake", gateway_signing_key="k" * 32, gateway_url="http://127.0.0.1:9",
        session_keepalive_seconds=0)
    store = Store(settings.database_url); await store.initialize(); objects = ObjectStore(tmp_path / "objects")
    backend = FakeSandboxBackend(); pool = SandboxPool(backend, {h: "" for h in Harness}, {h: 0 for h in Harness})
    catalog = HarnessCatalog(); broker = Broker(settings, store, objects, pool, Runtime(), catalog)

    async def stale_cleanup(*args, **kwargs):
        raise RuntimeError("stale_turn_lease")

    monkeypatch.setattr(store, "begin_turn_cleanup", stale_cleanup)
    try:
        profile = catalog.resolve("claude", "claude-4.6-sonnet", "standard")
        thread = await store.create_thread(ThreadCreate(harness=Harness.CLAUDE, model=profile.model,
            reasoning_level="standard", title="Stale cleanup"), profile, "a" * 64)
        turn = await broker.submit(thread.id,
            TurnCreate(message="run", idempotency_key="stale-cleanup-turn"))
        for _ in range(200):
            if turn.id not in broker.tasks:
                break
            await asyncio.sleep(.01)
        items = await store.items_after(thread.id)
        events = await store.events_after(turn.id, 0)
        assert not any(item.type.value == "error" for item in items)
        assert not any(event.payload.get("code") == "cleanup_failed" for event in events)
        assert turn.id not in broker.leases and turn.id not in broker.active_sandboxes
    finally:
        for sandbox in await pool.list_owned():
            await backend.delete(sandbox)
        await broker.close(); await pool.close(); await store.close()


@pytest.mark.parametrize('native_code',['other','harness_failed'])
@pytest.mark.parametrize('observed',['model_request_too_large','model_output_limit_reached','model_request_total_timeout'])
async def test_local_model_ingress_error_uses_durable_evidence(native_code,observed):
    class StoreStub:
        async def latest_model_activity_error(self,turn_id):return observed
    assert await reconcile_native_model_error(StoreStub(),'turn',native_code,'native failed')==(
        observed,observed)


async def test_genuine_upstream_error_is_not_rewritten_as_local_ingress_failure():
    class StoreStub:
        async def latest_model_activity_error(self,turn_id):return 'model_request_too_large'
    assert await reconcile_native_model_error(StoreStub(),'turn','model_service_overloaded','upstream 503')==(
        'model_service_overloaded','upstream 503')


async def test_orphan_reaper_keeps_late_visible_durable_allocation_without_handle():
    sandbox=SimpleNamespace(id='late-sandbox',handle=SandboxHandle(provider='fake',
        sandbox_id='late-sandbox',allocation_id='pending-allocation',profile_key='a'*63,
        revision='revision'),metadata={})
    deleted=[]
    async def empty():return set()
    async def retry():pass
    async def owned():return [sandbox]
    async def remove(value):deleted.append(value.id)
    async def allocations():return {('fake','pending-allocation')}
    pool=SimpleNamespace(backend=SimpleNamespace(delete=remove),retry_deletions=retry,
        managed_sandbox_keys=empty,list_owned=owned,
        sandbox_key=lambda value:(value.handle.provider,value.handle.sandbox_id))
    store=SimpleNamespace(active_sandbox_keys=empty,active_sandbox_allocations=allocations)
    await Broker.cleanup_startup_orphans(SimpleNamespace(pool=pool,store=store,active_sandboxes={}))
    assert deleted==[]


async def test_request_only_broker_persists_turn_without_starting_execution(tmp_path):
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(
        tmp_path/'request-only.db'),backend='fake',gateway_signing_key='k'*32,
        gateway_url='http://127.0.0.1:9')
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    backend=FakeSandboxBackend();pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    catalog=HarnessCatalog();broker=Broker(settings,store,objects,pool,Runtime(),catalog,
        execution_enabled=False);owner='a'*64
    try:
        profile=catalog.resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level='standard',title='Request only'),profile,owner)
        turn=await broker.submit(thread.id,TurnCreate(message='persist only',
            idempotency_key='request-only-turn'))
        await asyncio.sleep(.02)
        current=await store.get_turn(turn.id)
        assert current.state==TurnState.QUEUED
        assert broker.tasks=={}
        assert broker.status()['execution_enabled'] is False
    finally:
        await broker.close();await pool.close();await store.close()


@pytest.mark.parametrize("weighted_dispatch", [False, True])
async def test_request_only_submission_immediately_wakes_execution_broker(tmp_path, weighted_dispatch):
    class ReadyBus:
        def __init__(self):self.rows=[];self.changed=asyncio.Condition()
        async def latest_turn_ready_id(self):return str(len(self.rows))+"-0"
        async def publish_turn_ready(self,turn_id):
            async with self.changed:
                self.rows.append(turn_id);self.changed.notify_all()
        async def wait_turn_ready(self,after,block_ms=15_000):
            index=int(after.split('-',1)[0])
            async with self.changed:
                try:await asyncio.wait_for(self.changed.wait_for(
                    lambda:len(self.rows)>index),timeout=block_ms/1000)
                except asyncio.TimeoutError:return after,[]
                rows=self.rows[index:]
            return str(index+len(rows))+"-0",rows
        async def close(self):pass
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(
        tmp_path/'ready-turn.db'),backend='fake',gateway_signing_key='k'*32,
        gateway_url='http://127.0.0.1:9',recovery_scan_seconds=300,
        session_keepalive_seconds=0)
    if weighted_dispatch:
        from sandbox_harness.common.db.core import CoreRepository
        store = CoreRepository(settings.database_url, namespace="ready-turn")
    else:
        store = Store(settings.database_url)
    await store.initialize()
    store.events=ReadyBus()
    objects=ObjectStore(tmp_path/'objects');backend=FakeSandboxBackend()
    pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    catalog=HarnessCatalog();request_broker=Broker(settings,store,objects,pool,Runtime(),catalog,
        execution_enabled=False);worker=Broker(settings,store,objects,pool,Runtime(),catalog)
    try:
        await worker.start()
        profile=catalog.resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level='standard',title='Immediate ready'),profile,'a'*64)
        started=time.monotonic()
        turn=await request_broker.submit(thread.id,TurnCreate(message='wake immediately',
            idempotency_key='ready-turn'))
        async with asyncio.timeout(3):
            while True:
                current=await store.get_turn(turn.id)
                if current.state!=TurnState.QUEUED:break
                await asyncio.sleep(.01)
        assert time.monotonic()-started<2
        assert current.recovery_generation==1
        assert store.events.rows==[turn.id]
    finally:
        await request_broker.close();await worker.close();await pool.close();await store.close()


async def test_primary_unknown_sandbox_create_waits_for_reconciliation_without_terminal_failure(
        tmp_path,monkeypatch):
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(
        tmp_path/'primary-create-reconcile.db'),backend='fake',gateway_signing_key='k'*32,
        gateway_url='http://127.0.0.1:9',session_keepalive_seconds=0)
    store=Store(settings.database_url);await store.initialize();objects=ObjectStore(tmp_path/'objects')
    backend=FakeSandboxBackend();pool=SandboxPool(backend,{h:'' for h in Harness},{h:0 for h in Harness})
    catalog=HarnessCatalog();broker=Broker(settings,store,objects,pool,Runtime(),catalog)
    acquire=pool.acquire;calls=0
    async def uncertain(**kwargs):
        nonlocal calls;calls+=1
        if calls==1:raise RuntimeError('sandbox_creation_requires_reconciliation')
        return await acquire(**kwargs)
    monkeypatch.setattr(pool,'acquire',uncertain)
    try:
        profile=catalog.resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level='standard',title='Create reconciliation'),profile,'a'*64)
        turn=await broker.submit(thread.id,TurnCreate(message='run',
            idempotency_key='primary-create-reconcile-turn'))
        async with asyncio.timeout(3):
            while turn.id in broker.tasks:await asyncio.sleep(.01)
        waiting=await store.get_turn(turn.id)
        assert waiting.state==TurnState.RESTORING and not waiting.error_code
        assert not [item for item in await store.items_after(thread.id) if item.type.value=='error']
        broker._schedule(turn.id)
        async with asyncio.timeout(5):
            while True:
                current=await store.get_turn(turn.id)
                if current.state==TurnState.COMPLETED and turn.id not in broker.tasks:break
                await asyncio.sleep(.01)
        assert calls==2 and current.state==TurnState.COMPLETED
    finally:
        await broker.close();await pool.close();await store.close()


@pytest.mark.parametrize("group_result",[False,True])
async def test_request_only_broker_wakes_separate_live_writer_before_completion(tmp_path,group_result):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "input.db"),
        backend="fake", gateway_signing_key="k"*32, gateway_url="http://127.0.0.1:9", session_keepalive_seconds=0)
    store=Store(settings.database_url)
    await store.initialize()
    pool=SandboxPool(FakeSandboxBackend(),{h:'' for h in Harness},{h:0 for h in Harness})
    runtime=LiveInputRuntime()
    runtime.project_files=[]
    catalog=HarnessCatalog()
    worker=Broker(settings,store,ObjectStore(tmp_path/'objects'),pool,runtime,catalog)
    api=Broker(settings,store,worker.objects,pool,runtime,catalog,execution_enabled=False)
    profile=catalog.resolve('codex','gpt-5.6','standard')
    thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
        reasoning_level='standard',title='Steer'),profile,'owner')
    ready=asyncio.Queue()
    class Bus:
        async def publish_turn_ready(self,tid):
            await ready.put(tid)
        async def wait_turn_ready(self,cursor):
            return cursor,[await ready.get()]
        async def publish(self,event):pass
        async def publish_live(self,*args):pass
        async def publish_job_ready(self,*args):pass
    store.events=Bus()
    loop=asyncio.create_task(worker._ready_loop('0-0'))
    worker.recovery_task=asyncio.create_task(asyncio.sleep(60))
    try:
        turn=await worker.submit(thread.id,TurnCreate(message='first',idempotency_key='live-original'))
        async with asyncio.timeout(6):
            while turn.id not in worker.input_wakes:
                await asyncio.sleep(.01)
            await asyncio.sleep(.1)
            assert not runtime.release.is_set()
            if group_result:
                from sandbox_harness.common.contracts.job_contracts import JobGroupCreate,JobRequest,JobState,JobKind
                requests=[JobRequest(local_job_id=f'job-{i}',kind=JobKind.OPERATION,adapter='fake',
                    descriptor_id='fake',descriptor_version='1',descriptor_digest='a'*64,
                    idempotency_key=f'append-job-{i}',parameters={}) for i in range(2)]
                group,jobs=await store.create_job_group('owner',JobGroupCreate(thread_id=thread.id,
                    origin_turn_id=turn.id,idempotency_key='append-group-key',jobs=requests))
                await store.transition_job(jobs[0].id,JobState.SUCCEEDED,expected_generation=0,result={})
                await asyncio.sleep(.1)
                assert not runtime.release.is_set()
                await store.transition_job(jobs[1].id,JobState.SUCCEEDED,expected_generation=0,result={})
                await runtime.release.wait()
                while turn.id in worker.tasks:
                    await asyncio.sleep(.02)
                assert len(runtime.live_inputs)==1 and group.id in runtime.live_inputs[0]
                assert (await store.get_job_outbox(group.id)).state=='delivered'
                assert not await store.list_turn_inputs(turn.id)
                assert (await store.get_turn(turn.id)).state==TurnState.COMPLETED
                return
            for text in ['one','two']:
                await store.create_turn_input(turn.id,TurnInputCreate(message=text,
                    idempotency_key='live-append-'+text),'owner')
            appended=(await store.list_turn_inputs(turn.id))[-1]
            assert not await api.try_deliver_input(appended)
            await runtime.release.wait()
            while turn.id in worker.tasks:
                await asyncio.sleep(.02)
            assert runtime.live_inputs[0]=='one'
            assert runtime.live_inputs+runtime.messages[1:]==['one','two']
            assert [r.status for r in await store.list_turn_inputs(turn.id)]==['applied','applied']
    finally:
        loop.cancel()
        await asyncio.gather(loop,return_exceptions=True)
        store.events=None
        await worker.close()
        await store.close()


@pytest.mark.parametrize('cancel',[False,True])
async def test_late_primary_at_full_capacity_recovers_once_or_cancels(tmp_path,cancel):
    from sandbox_harness.common.db.core import CoreRepository
    class LostResponse(FakeSandboxBackend):
        creates=0
        async def create(self,request):
            self.creates+=1
            await super().create(request)
            raise SandboxCreateOutcomeUnknown("lost")
    class CountingRuntime(Runtime):
        runs=0
        async def run(self,sandbox,**kwargs):
            self.runs+=1
            async for event in super().run(sandbox,**kwargs):yield event
    backend=LostResponse()
    settings=Settings(data_root=tmp_path,backend="fake",gateway_signing_key="k"*32,
        primary_sandbox_reconcile_seconds=1,session_keepalive_seconds=0)
    core=CoreRepository("sqlite+aiosqlite:///"+str(tmp_path/"late.db"),namespace=backend.namespace)
    await core.initialize()
    pool=SandboxPool(backend,{h:"" for h in Harness},{h:0 for h in Harness},max_sandboxes=1,
        ownership=core.ownership,provision_ttl_seconds=settings.primary_sandbox_provision_ttl_seconds)
    runtime=CountingRuntime()
    catalog=HarnessCatalog()
    broker=Broker(settings,core,ObjectStore(tmp_path/"objects"),pool,runtime,catalog)
    try:
        profile=catalog.resolve("codex","gpt-5.6","standard")
        thread=await core.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model),profile,"owner")
        turn=await broker.submit(thread.id,TurnCreate(message="start",idempotency_key="lost-create"))
        task=broker.tasks[turn.id]
        async with asyncio.timeout(5):
            while (await core.latest_turn_environment_phases([turn.id])).get(turn.id,{}).get(
                    "environment_phase")!="reconciling_sandbox":
                await asyncio.sleep(.01)
        if cancel:
            await core.request_turn_cancel(turn.id)
        await asyncio.wait_for(task,7)
        final=await core.get_turn(turn.id)
        assert backend.creates==1
        assert runtime.runs==(0 if cancel else 1)
        assert final.state==(TurnState.CANCELLED if cancel else TurnState.COMPLETED),final.error_code
    finally:
        await broker.close()
        await pool.close()
        await core.close()
