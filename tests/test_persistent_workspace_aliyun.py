from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from test_persistent_workspace import policy
from sandbox_harness.common.contracts.domain import Harness
from sandbox_harness.common.contracts.persistent_workspace import PersistentWorkspaceMount
from sandbox_harness.common.contracts.sandbox_contracts import (
    SandboxCreateRequest,SandboxProfile,SandboxProfileUnavailable)
from sandbox_harness.common.sandbox.sandbox_aliyun import AliyunSandboxBackend,_E2BClient
from sandbox_harness.common.sandbox.aliyun_persistent_workspace import (
    AliyunAgenticFSOptions)


def request(value,*,digest=None,mount_dir='/mnt/updream'):
    mount=PersistentWorkspaceMount(provider='aliyun-agenticfs',binding_id='a'*64,generation=1,
        mount_ref='updream-user-a1',mount_dir=mount_dir,policy_digest=digest or value.digest())
    return SandboxCreateRequest(harness=Harness.CODEX,profile=SandboxProfile(
        profile_id='primary-codex',revision='revision',provider='aliyun',
        provider_ref='template',runtime_contract='runtime/v1',
        runtime_bundle_digest='c'*64,runtime_code_bundle_digest='d'*64),
        environment={},ttl_seconds=300,allocation_id='allocation',workspace=mount)


async def test_e2b_client_forwards_named_volume_mounts(monkeypatch):
    from e2b import AsyncSandbox
    create=AsyncMock(return_value=SimpleNamespace(sandbox_id='sandbox'))
    monkeypatch.setattr(AsyncSandbox,'create',create)
    client=_E2BClient(api_key='e2b_'+'1'*40,api_url='https://api.sandbox.test',
        domain='sandbox.test',request_timeout_seconds=10)
    await client.create(template='template',timeout=300,metadata={'key':'value'},envs={},
        volume_mounts={'/mnt/updream':'updream-user-a1'})
    assert create.await_args.kwargs['volume_mounts']=={
        '/mnt/updream':'updream-user-a1'}


def backend(value):
    return AliyunSandboxBackend(api_key='key',api_url='https://api.sandbox.test',
        domain='sandbox.test',timeout_seconds=600,namespace='test',client=object(),
        health_transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'status':'ok'})),
        persistent_workspace_policy=value)


def test_aliyun_workspace_options_use_frozen_policy_and_template_network(tmp_path):
    value=policy(tmp_path);instance=backend(value)
    metadata,volumes=instance._workspace_options(request(value))
    assert volumes=={'/mnt/updream':'updream-user-a1'}
    assert metadata['fc.sandbox.auth.role']==AliyunAgenticFSOptions.from_policy(value).role_arn
    assert metadata['fc.sandbox.network.vpc']==(
        '{"securityGroupId":"sg-uf68z63kpqcjike1dx9f",'
        '"vSwitchIds":["vsw-uf61eit3xy63ge7rzpmdn"],'
        '"vpcId":"vpc-uf6vyypwp2gwxeyz9zg8q"}')


@pytest.mark.parametrize('change',[
    {'digest':'f'*64},
    {'mount_dir':'/mnt/other'},
])
def test_aliyun_workspace_options_reject_stale_or_changed_binding(tmp_path,change):
    value=policy(tmp_path);instance=backend(value)
    with pytest.raises(SandboxProfileUnavailable):instance._workspace_options(
        request(value,**change))


def test_aliyun_workspace_options_are_empty_for_cas_request(tmp_path):
    value=policy(tmp_path);instance=backend(value)
    plain=request(value)
    plain=SandboxCreateRequest(harness=plain.harness,profile=plain.profile,
        environment={},ttl_seconds=300,allocation_id='plain')
    assert instance._workspace_options(plain)==({}, {})
