from pathlib import Path

import pytest

from sandbox_harness.common.contracts.persistent_workspace import (
    PersistentWorkspaceMount,PersistentWorkspacePolicy)
from sandbox_harness.common.contracts.domain import Harness
from sandbox_harness.common.contracts.sandbox_contracts import (
    SandboxCreateRequest,SandboxProfile)
from sandbox_harness.common.sandbox.allocation_identity import (decode_request,encode_request)
from sandbox_harness.common.configuration.config import (
    Settings,load_persistent_workspace_policy)
from sandbox_harness.common.sandbox.sandbox_factory import build_sandbox_backend


def policy(tmp_path:Path,**updates):
    value={
        'schema_version':1,'enabled':True,'provider':'aliyun-agenticfs',
        'authority_id':'03210bn3qsr9c4ih9zs','sandbox_providers':['aliyun'],'fallback':'cas',
        'provision_for':'authenticated_users','mount_dir':'/mnt/updream',
        'provisioning':{
            'registration_trigger':True,'sandbox_access_trigger':True,
            'background_backfill_enabled':False,'concurrency':2,'retry_attempts':10,
            'retry_initial_seconds':30,'retry_backoff_multiplier':2,
            'retry_max_seconds':3600},
        'provider_options':{
            'team_id':'3464a337-0bd0-4874-846d-0bc3ef00859c','region':'cn-shanghai',
            'azone':'cn-shanghai-f','vpc_id':'vpc-uf6vyypwp2gwxeyz9zg8q',
            'vswitch_id':'vsw-uf61eit3xy63ge7rzpmdn',
            'security_group_id':'sg-uf68z63kpqcjike1dx9f',
            'role_arn':'acs:ram::1364542976939899:role/agenticfs',
            'uid':10002,'gid':10002,'resource_prefix':'updream-user',
            'maintenance_template_id':'zu5vy269mmlpga8vro7b'},
        'quota':{'initial_bytes':10*1024**3,'initial_files':100000,'auto_expand':True,
            'expand_ratio':1.5,'expand_min_bytes':10*1024**3,'maximum_bytes':100*1024**3},
        'gc':{'interval_seconds':3600,'start_ratio':.8,'emergency_ratio':.95,
            'staging_ttl_seconds':3600,'superseded_generations':2,
            'acceleration_grace_seconds':604800,'delete_batch_size':1000,'concurrency':2},
        'maintenance':{'sandbox_timeout_seconds':600,'concurrency':2},
    }
    value.update(updates);return PersistentWorkspacePolicy.model_validate(value)


def test_policy_loads_with_canonical_digest_and_all_operational_limits(tmp_path):
    value=policy(tmp_path)
    digest=value.digest()
    assert len(digest)==64 and value.mount_dir=='/mnt/updream'
    assert value.provisioning.retry_attempts==10
    assert value.quota.maximum_bytes==100*1024**3
    assert value.gc.start_ratio==.8 and value.gc.emergency_ratio==.95
    assert value.provider_options['uid']==value.provider_options['gid']==10002
    assert value.model_dump(mode='json')['provider']=='aliyun-agenticfs'
    assert value.digest()==digest


@pytest.mark.parametrize('change,error',[
    ({'mount_dir':'/workspace'},'persistent_workspace_mount_path_invalid'),
    ({'mount_dir':'/mnt/.hidden'},'persistent_workspace_mount_path_invalid'),
    ({'fallback':'none'},'literal_error'),
    ({'quota':{'initial_bytes':20*1024**3,'initial_files':100000,'auto_expand':True,
        'expand_ratio':1.5,'expand_min_bytes':10*1024**3,'maximum_bytes':10*1024**3}},
        'persistent_workspace_quota_bounds_invalid'),
    ({'gc':{'interval_seconds':3600,'start_ratio':.97,'emergency_ratio':.95,
        'staging_ttl_seconds':3600,'superseded_generations':2,
        'acceleration_grace_seconds':604800,'delete_batch_size':1000,'concurrency':2}},
        'persistent_workspace_gc_thresholds_invalid'),
])
def test_policy_rejects_unsafe_or_incoherent_configuration(tmp_path,change,error):
    with pytest.raises(ValueError,match=error):policy(tmp_path,**change)


def test_policy_file_is_strict_yaml_and_digest_is_stable(tmp_path):
    value=policy(tmp_path);path=tmp_path/'policy.yaml'
    import yaml
    path.write_text(yaml.safe_dump(value.model_dump(mode='json'),sort_keys=True))
    loaded,digest=PersistentWorkspacePolicy.load(path)
    assert loaded==value and digest==value.digest()
    path.write_text(path.read_text()+'unknown: true\n')
    with pytest.raises(ValueError):PersistentWorkspacePolicy.load(path)


def test_common_policy_accepts_future_provider_options_without_interpreting_them(tmp_path):
    value=policy(tmp_path,provider='future-volume',provider_options={
        'endpoint':'provider-owned','nested':{'mode':'fast'}})
    assert value.provider=='future-volume'
    assert value.provider_options['nested']=={'mode':'fast'}


def test_frozen_mount_identity_is_provider_neutral_and_credential_free():
    mount=PersistentWorkspaceMount(provider='aliyun-agenticfs',binding_id='a'*64,generation=3,
        mount_ref='updream-user-1234',mount_dir='/mnt/updream',policy_digest='b'*64)
    assert mount.to_mapping()=={
        'provider':'aliyun-agenticfs','binding_id':'a'*64,'generation':3,
        'mount_ref':'updream-user-1234','mount_dir':'/mnt/updream','policy_digest':'b'*64}
    assert PersistentWorkspaceMount.from_mapping(mount.to_mapping())==mount
    assert 'role' not in mount.to_mapping() and 'credential' not in mount.to_mapping()


@pytest.mark.parametrize('values',[
    {'provider':'Ali','binding_id':'a'*64,'generation':0,'mount_ref':'volume',
        'mount_dir':'/mnt/updream','policy_digest':'b'*64},
    {'provider':'aliyun-agenticfs','binding_id':'short','generation':0,'mount_ref':'volume',
        'mount_dir':'/mnt/updream','policy_digest':'b'*64},
    {'provider':'aliyun-agenticfs','binding_id':'a'*64,'generation':-1,'mount_ref':'volume',
        'mount_dir':'/mnt/updream','policy_digest':'b'*64},
    {'provider':'aliyun-agenticfs','binding_id':'a'*64,'generation':0,'mount_ref':'../volume',
        'mount_dir':'/mnt/updream','policy_digest':'b'*64},
])
def test_frozen_mount_rejects_unsafe_identity(values):
    with pytest.raises(ValueError):PersistentWorkspaceMount(**values)


def test_sandbox_request_round_trips_frozen_workspace_identity():
    mount=PersistentWorkspaceMount(provider='aliyun-agenticfs',binding_id='a'*64,generation=3,
        mount_ref='updream-user-1234',mount_dir='/mnt/updream',policy_digest='b'*64)
    request=SandboxCreateRequest(harness=Harness.CODEX,profile=SandboxProfile(
        profile_id='primary-codex',revision='revision',provider='aliyun',
        provider_ref='template',runtime_contract='runtime/v1',
        runtime_bundle_digest='c'*64,runtime_code_bundle_digest='d'*64),
        environment={},ttl_seconds=300,allocation_id='allocation',workspace=mount)
    restored=decode_request(encode_request(request))
    assert restored==request and restored.workspace==mount
    assert 'role_arn' not in encode_request(request)


def test_legacy_sandbox_request_without_workspace_still_round_trips():
    request=SandboxCreateRequest(harness=Harness.CODEX,profile=SandboxProfile(
        profile_id='primary-codex',revision='revision',provider='aliyun',
        provider_ref='template',runtime_contract='runtime/v1',
        runtime_bundle_digest='c'*64,runtime_code_bundle_digest='d'*64),
        environment={},ttl_seconds=300,allocation_id='allocation')
    assert decode_request(encode_request(request))==request


def test_settings_load_policy_only_when_feature_is_enabled(tmp_path):
    value=policy(tmp_path);path=tmp_path/'policy.yaml'
    import yaml
    path.write_text(yaml.safe_dump(value.model_dump(mode='json'),sort_keys=True))
    disabled=Settings(backend='fake',persistent_workspace_enabled=False,
        persistent_workspace_policy_path=tmp_path/'missing.yaml')
    assert load_persistent_workspace_policy(disabled) is None
    enabled=Settings(backend='aliyun',persistent_workspace_enabled=True,
        persistent_workspace_policy_path=path)
    loaded=load_persistent_workspace_policy(enabled)
    assert loaded and loaded.digest()==value.digest()
    with pytest.raises(ValueError,match='persistent_workspace_policy_unavailable'):
        load_persistent_workspace_policy(enabled.model_copy(update={
            'persistent_workspace_policy_path':tmp_path/'missing.yaml'}))


def test_aliyun_factory_receives_validated_persistent_workspace_policy(tmp_path):
    value=policy(tmp_path);path=tmp_path/'policy.yaml'
    import yaml
    path.write_text(yaml.safe_dump(value.model_dump(mode='json'),sort_keys=True))
    settings=Settings(backend='aliyun',persistent_workspace_enabled=True,
        persistent_workspace_policy_path=path,aliyun_sandbox_api_key='e2b_'+'1'*40,
        aliyun_sandbox_gateway_url='http://10.0.0.1:29882',
        aliyun_sandbox_proxy_url='http://10.0.0.1:29883')
    backend=build_sandbox_backend(settings)
    try:assert backend.persistent_workspace_policy==value
    finally:
        import asyncio
        asyncio.run(backend.aclose())
