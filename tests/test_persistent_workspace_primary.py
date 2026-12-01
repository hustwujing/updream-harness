from pathlib import Path
from types import SimpleNamespace

import asyncio
from fastapi.testclient import TestClient
from test_persistent_workspace import policy
from sandbox_harness.common.catalog.catalog import HarnessCatalog
from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.contracts.domain import Harness,TurnCreate,TurnState
from sandbox_harness.common.contracts.persistent_workspace import PersistentWorkspaceMount
from sandbox_harness.common.contracts.sandbox_contracts import SandboxCreateRequest,SandboxProfile
from sandbox_harness.common.execution.turn_broker import Broker
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.sandbox.pool import SandboxPool
from sandbox_harness.common.sandbox.sandbox import FakeSandboxBackend
from sandbox_harness.services.api.app import create_app


def policy_file(tmp_path):
    import yaml
    value=policy(tmp_path).model_copy(update={'sandbox_providers':('fake',)})
    path=tmp_path/'policy.yaml'
    path.write_text(yaml.safe_dump(value.model_dump(mode='json'),sort_keys=True))
    return value,path


async def test_authenticated_old_user_turn_enqueues_ensure_without_waiting_for_provider(tmp_path):
    value,path=policy_file(tmp_path);calls=[]
    profile=HarnessCatalog().resolve('codex','gpt-5.6','standard')
    thread=SimpleNamespace(id='t'*32,owner_id='o'*64,harness=Harness.CODEX,
        model=profile.model,reasoning_level='standard')
    turn=SimpleNamespace(id='u'*32,harness=Harness.CODEX,model=profile.model,
        reasoning_effort=profile.reasoning_effort,state=TurnState.QUEUED)
    class Store:
        async def get_thread(self,thread_id):return thread
        async def get_sandbox_control(self,*args):return None
        async def create_turn(self,*args,**kwargs):return turn,True,False
        async def attach_suppressed_job_context(self,*args):return 0
        async def attach_undelivered_internal_context(self,*args):return 0
        async def ensure_persistent_workspace(self,owner_id,selected,authenticated):
            calls.append((owner_id,selected.digest(),authenticated));return {'state':'PROVISIONING'}
    settings=Settings(_env_file=None,backend='fake',persistent_workspace_enabled=True,
        persistent_workspace_policy_path=path,gateway_signing_key='k'*32)
    pool=SimpleNamespace(images={Harness.CODEX:'image'})
    broker=Broker(settings,Store(),SimpleNamespace(),pool,SimpleNamespace(),HarnessCatalog(),
        execution_enabled=False)
    result=await broker.submit(thread.id,TurnCreate(message='run',idempotency_key='ensure-key'),
        network_access='public')
    assert result is turn and calls==[(thread.owner_id,value.digest(),True)]


class RecordingBackend(FakeSandboxBackend):
    def __init__(self):super().__init__(namespace='test');self.requests=[]
    async def create(self,request,*args,**kwargs):
        if isinstance(request,SandboxCreateRequest):self.requests.append(request)
        return await super().create(request,*args,**kwargs)


async def test_ready_workspace_bypasses_pristine_warm_pool_and_freezes_request(tmp_path):
    backend=RecordingBackend();images={h:'image' for h in Harness}
    pool=SandboxPool(backend,images,{h:0 for h in Harness})
    profile=pool.profile_resolver.resolve(Harness.CODEX,'image')
    warm=await backend.create(SandboxCreateRequest(harness=Harness.CODEX,profile=profile,
        environment={},ttl_seconds=300,allocation_id='warm'))
    pool._warm[Harness.CODEX].append(warm);backend.requests.clear()
    mount=PersistentWorkspaceMount(provider='aliyun-agenticfs',binding_id='a'*64,
        generation=1,mount_ref='provider-mount',mount_dir='/mnt/updream',policy_digest='b'*64)
    try:
        sandbox=await pool.acquire(thread_id='t'*32,turn_id='u'*32,harness=Harness.CODEX,
            environment={},workspace=mount)
        assert sandbox.id!=warm.id and backend.requests[-1].workspace==mount
        assert pool._warm[Harness.CODEX]==[warm]
    finally:await pool.close()


def test_completed_registration_creates_only_durable_async_intent(tmp_path):
    value,path=policy_file(tmp_path);database='sqlite+aiosqlite:///'+str(tmp_path/'core.db')
    settings=Settings(_env_file=None,data_root=tmp_path,database_url=database,backend='fake',
        persistent_workspace_enabled=True,persistent_workspace_policy_path=path,
        aliyun_openapi_access_key_id='test',aliyun_openapi_access_key_secret='test',
        gateway_signing_key='k'*32,session_signing_key='s'*32,
        model_catalog_discovery=False,warm_pool_codex=0,warm_pool_claude=0,
        warm_pool_deepseek=0)
    with TestClient(create_app(settings)) as client:
        response=client.post('/api/auth/register',json={
            'username':'workspace.user','password':'workspace user password'})
        assert response.status_code==200
    async def inspect():
        store=CoreRepository(database,namespace=settings.namespace)
        try:
            await store.initialize()
            operations=await store.list_persistent_workspace_operations()
            binding_id=operations[0]['binding_id']
            binding=await store.get_persistent_workspace(binding_id)
            return binding,operations
        finally:await store.close()
    binding,operations=asyncio.run(inspect())
    assert binding['state']=='PROVISIONING'
    assert len(operations)==1 and operations[0]['state']=='PENDING'
