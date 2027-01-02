import hashlib
import errno
from pathlib import Path
import tarfile

import pytest
from fastapi.testclient import TestClient
import httpx

import sandbox_runtime.app as runtime_app
from sandbox_runtime.checkpoint_snapshots import CheckpointSnapshots
from sandbox_runtime.persistent_workspace import PersistentWorkspaceMirror
from sandbox_harness.common.contracts.domain import Harness
from sandbox_harness.common.contracts.persistent_workspace import PersistentWorkspaceMount
from sandbox_harness.common.sandbox.runtime import RuntimeClient,RuntimeTransferError
from sandbox_harness.common.sandbox.sandbox import Sandbox


def mirror(tmp_path):
    workspace=tmp_path/'workspace';workspace.mkdir()
    for name in ('project','state'):(workspace/name).mkdir()
    builder=CheckpointSnapshots(workspace,('project','state'),tmp_path/'snapshots',1024**3)
    value=PersistentWorkspaceMirror(workspace,builder.build_archive,require_mount=False)
    mount=tmp_path/'mount';mount.mkdir()
    value.configure(mount_dir=str(mount),binding_id='a'*64,generation=1,thread_id='t'*32)
    return value,workspace,mount


async def test_publish_and_fresh_restore_require_exact_checkpoint_identity(tmp_path):
    value,workspace,mount=mirror(tmp_path)
    (workspace/'project/source.txt').write_text('source')
    (workspace/'state/native.json').write_text('{"thread":"native"}')
    archive=tmp_path/'expected.tar';value.build_archive(archive)
    digest=hashlib.sha256(archive.read_bytes()).hexdigest();size=archive.stat().st_size
    assert await value.publish(digest,size)=={'sha256':digest,'size':size}
    (workspace/'project/source.txt').unlink();(workspace/'state/native.json').unlink()
    assert await value.restore(digest,size)
    assert (workspace/'project/source.txt').read_text()=='source'
    assert (workspace/'state/native.json').read_text()=='{"thread":"native"}'
    assert await value.restore('b'*64,size) is False


async def test_publish_rejects_workspace_changed_after_cas_checkpoint(tmp_path):
    value,workspace,mount=mirror(tmp_path)
    (workspace/'project/source.txt').write_text('before')
    archive=tmp_path/'expected.tar';value.build_archive(archive)
    digest=hashlib.sha256(archive.read_bytes()).hexdigest();size=archive.stat().st_size
    (workspace/'project/source.txt').write_text('after')
    with pytest.raises(ValueError,match='persistent_workspace_checkpoint_changed'):
        await value.publish(digest,size)
    assert not list((mount/'threads'/('t'*32)/'snapshots').glob(digest+'*'))


async def test_publish_prunes_only_superseded_cas_verified_generations(tmp_path):
    value,workspace,mount=mirror(tmp_path);value.superseded_generations=1
    published=[]
    for content in ('one','two','three'):
        source=workspace/'project/source.txt';source.write_text(content)
        archive=tmp_path/(content+'.tar');value.build_archive(archive)
        digest=hashlib.sha256(archive.read_bytes()).hexdigest()
        published.append(digest);await value.publish(digest,archive.stat().st_size)
    snapshots=mount/'threads'/('t'*32)/'snapshots'
    retained={path.stem for path in snapshots.glob('*.json')}
    assert retained==set(published[-2:])


async def test_quota_pressure_prunes_old_mirrors_and_retries_only_once(tmp_path):
    value,workspace,mount=mirror(tmp_path)
    source=workspace/'project/source.txt';source.write_text('old')
    old=tmp_path/'old.tar';value.build_archive(old)
    old_digest=hashlib.sha256(old.read_bytes()).hexdigest()
    await value.publish(old_digest,old.stat().st_size)
    source.write_text('new');expected=tmp_path/'new.tar';value.build_archive(expected)
    digest=hashlib.sha256(expected.read_bytes()).hexdigest();calls=0
    original=value.build_archive
    def pressured(path):
        nonlocal calls
        calls+=1
        if calls==1:raise OSError(errno.ENOSPC,'full')
        return original(path)
    value.build_archive=pressured
    assert await value.publish(digest,expected.stat().st_size)=={
        'sha256':digest,'size':expected.stat().st_size}
    snapshots=mount/'threads'/('t'*32)/'snapshots'
    assert calls==2 and not (snapshots/(old_digest+'.tar')).exists()


def test_binding_identity_conflict_fails_closed(tmp_path):
    value,workspace,mount=mirror(tmp_path)
    other=PersistentWorkspaceMirror(workspace,value.build_archive,require_mount=False)
    with pytest.raises(ValueError,match='persistent_workspace_binding_conflict'):
        other.configure(mount_dir=str(mount),binding_id='b'*64,generation=1,
            thread_id='t'*32)


def configure_payload(mount,*,child=False):
    return {'thread_id':'t'*32,'turn_id':'u'*32,'sandbox_id':'sandbox',
        'capability_token':'x'*32,'gateway_url':'http://gateway:28600','harness':'codex',
        'model':'gpt-5.6','proxy_url':'http://proxy:28601','child_mode':child,
        'persistent_workspace_mount_dir':str(mount),
        'persistent_workspace_binding_id':'a'*64,
        'persistent_workspace_generation':1}


def test_runtime_http_publishes_and_restores_only_primary_binding(tmp_path,monkeypatch):
    workspace=tmp_path/'workspace';run=tmp_path/'run';mount=tmp_path/'mount'
    for path in (workspace,run,mount):path.mkdir()
    monkeypatch.setattr(runtime_app,'WORKSPACE',workspace)
    monkeypatch.setattr(runtime_app,'RUN',run)
    monkeypatch.setattr(runtime_app,'OUTPUTS',workspace/'outputs')
    monkeypatch.setattr(runtime_app.os.path,'ismount',lambda value:Path(value)==mount)
    app=runtime_app.create_app()
    with TestClient(app) as client:
        rejected=client.post('/v1/configure',json=configure_payload(mount,child=True))
        assert rejected.status_code==400
        configured=client.post('/v1/configure',json=configure_payload(mount))
        assert configured.status_code==200,configured.text
        (workspace/'project/work').mkdir(parents=True,exist_ok=True)
        source=workspace/'project/work/source.txt';source.write_text('persistent')
        archive=tmp_path/'expected.tar'
        CheckpointSnapshots(workspace,('project','state'),tmp_path/'build',1024**3).build_archive(archive)
        digest=hashlib.sha256(archive.read_bytes()).hexdigest();size=archive.stat().st_size
        published=client.post('/v1/persistent-workspace/checkpoints',json={
            'sha256':digest,'size':size})
        assert published.status_code==200 and published.json()['sha256']==digest
        source.unlink()
        restored=client.post('/v1/persistent-workspace/restore',json={
            'sha256':digest,'size':size})
        assert restored.json()=={'restored':True} and source.read_text()=='persistent'


async def test_host_runtime_client_sends_frozen_binding_and_treats_miss_as_cas_fallback():
    requests=[]
    def respond(request):
        requests.append(request)
        if request.url.path=='/v1/configure':return httpx.Response(200,json={'configured':True})
        if request.url.path=='/v1/persistent-workspace/restore':
            return httpx.Response(200,json={'restored':False})
        return httpx.Response(200,json={'sha256':'c'*64,'size':10})
    runtime=RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='sandbox',harness=Harness.CODEX,image='image',
        runtime_url='http://runtime',metadata={});sandbox.thread_id='t'*32;sandbox.turn_id='u'*32
    mount=PersistentWorkspaceMount(provider='aliyun-agenticfs',binding_id='a'*64,
        generation=2,mount_ref='provider-ref',mount_dir='/mnt/updream',policy_digest='b'*64)
    await runtime.inject(sandbox,capability_token='x'*32,gateway_url='http://gateway:1',
        proxy_url='http://proxy:2',harness='codex',model='gpt-5.6',
        persistent_workspace=mount)
    payload=__import__('json').loads(requests[-1].content)
    assert payload['persistent_workspace_mount_dir']=='/mnt/updream'
    assert payload['persistent_workspace_binding_id']=='a'*64
    assert payload['persistent_workspace_generation']==2
    assert not await runtime.restore_persistent_checkpoint(sandbox,'sha256:'+'c'*64,10)
    assert await runtime.publish_persistent_checkpoint(sandbox,'sha256:'+'c'*64,10)


async def test_host_runtime_client_surfaces_stable_quota_error():
    runtime=RuntimeClient(transport=httpx.MockTransport(lambda request:httpx.Response(
        409,json={'detail':'persistent_workspace_quota_exceeded'})))
    sandbox=Sandbox(id='sandbox',harness=Harness.CODEX,image='image',
        runtime_url='http://runtime',metadata={})
    with pytest.raises(RuntimeTransferError,match='persistent_workspace_quota_exceeded'):
        await runtime.publish_persistent_checkpoint(sandbox,'sha256:'+'c'*64,10)


async def test_persistent_mirror_uses_verified_snapshot_not_second_workspace_walk(tmp_path):
    value,workspace,mount=mirror(tmp_path)
    (workspace/'project/source.txt').write_text('v1')
    source=tmp_path/'snapshot.tar'
    value.build_archive(source)
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    (workspace/'project/source.txt').write_text('v2')
    value.build_archive=lambda path:pytest.fail('workspace repacked')
    result=await value.publish(digest,source.stat().st_size,source)
    assert result['sha256']==digest
    assert value._paths(digest)[0].read_bytes()==source.read_bytes()
    with pytest.raises(ValueError,match='persistent_workspace_checkpoint_changed'):
        await value.publish('f'*64,source.stat().st_size,source)


@pytest.mark.parametrize('harness',['codex','claude','deepseek'])
def test_mirror_restore_finishes_deferred_skill_install(tmp_path,monkeypatch,harness):
    from sandbox_runtime.skills import destination_root
    workspace=tmp_path/'workspace'
    mount=tmp_path/'mount'
    mount.mkdir()
    workspace.mkdir()
    monkeypatch.setattr(runtime_app,'WORKSPACE',workspace)
    monkeypatch.setattr(runtime_app,'RUN',tmp_path/'run')
    monkeypatch.setattr(runtime_app,'OUTPUTS',workspace/'outputs')
    monkeypatch.setattr(runtime_app.os.path,'ismount',lambda value:Path(value)==mount)
    monkeypatch.setenv('SANDBOX_RUNTIME_SKILL_ROOT',str(Path(__file__).resolve().parents[1]/'runtime/skills'))
    installed=[]
    def capture(name,**attrs):
        if name=='runtime.skills.materialized':
            installed.append((attrs['harness'],attrs['skill_count']))
    monkeypatch.setattr(runtime_app,'event',capture)
    payload={**configure_payload(mount),'harness':harness,'skill_ids':['anatomy'],'defer_skill_install':True}
    with TestClient(runtime_app.create_app()) as client:
        assert client.post('/v1/configure',json=payload).status_code==200
        link=destination_root(harness,workspace)/'anatomy'
        assert not link.exists()
        marker=workspace/'project/work/marker'
        marker.parent.mkdir(parents=True,exist_ok=True)
        marker.write_text('kept')
        archive=tmp_path/'checkpoint.tar'
        CheckpointSnapshots(workspace,('project','state'),tmp_path/'build',1024**3).build_archive(archive)
        request={'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'size':archive.stat().st_size}
        route='/v1/persistent-workspace/'
        assert client.post(route+'restore',json=request).json()=={'restored':False}
        assert installed==[] and not link.exists()
        assert client.post(route+'checkpoints',json=request).status_code==200
        marker.unlink()
        assert client.post(route+'restore',json=request).json()=={'restored':True}
        assert marker.read_text()=='kept'
        assert link.is_symlink() and (link/'SKILL.md').is_file()
        assert installed==[(harness,1)]
