"""Actual PostgreSQL checks for the private operator inbox."""
import hashlib
import os
import uuid
import pytest
import asyncpg

from sandbox_harness.services.reference_service import sync
from sandbox_harness.services.reference_service.repository import Catalog,migrate
from sandbox_harness.services.reference_service.packages import InvalidPackage
from reference_packages_fixture import material,export

pytestmark=pytest.mark.skipif(not os.getenv('REFERENCE_TEST_DSN'),reason='isolated PostgreSQL only')


@pytest.fixture
async def catalog(tmp_path,monkeypatch):
    db=await asyncpg.connect(os.environ['REFERENCE_TEST_DSN'])
    name='sy_'+uuid.uuid4().hex
    await db.execute('CREATE SCHEMA '+name)
    try:
        await db.execute('SET search_path TO '+name)
        await migrate(db)
        inbox=tmp_path/'inbox'
        inbox.mkdir(mode=0o700)
        yield db,Catalog(db),inbox,tmp_path/'objects'
    finally:
        await db.execute('DROP SCHEMA '+name+' CASCADE')
        await db.close()


def send(inbox,revision,*,scope='all',version=1,ids=(1,),shared=False):
    def change(row):
        index=int(row['id'],16)-1
        row.update(id=f'{ids[index]:032x}',version=version)
    entries=[('character',material('character',pack_id='c'+str(i),canonical_name='Name'+str(i))) for i in ids]
    if shared:
        from reference_packages_fixture import archive
        entries=[('shared',archive([('library.json','{"kind":"shared","slug":"shared_assets"}'),
            ('files/styles.json','{"styles":[{"style_id":"blue","name":"Blue"}]}'),
            ('files/subtitles.json','{"styles":[{"style_id":"plain","name":"Plain"}]}')]))]
    path=export(inbox.parent,entries,header=dict(scope=scope,revision=revision),change=change)
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    return path.rename(inbox/f'{revision}-{digest}.zip')


async def page(repo):
    return await repo.search(query='',types=['character','style','subtitle'],limit=20,
                             owner_id='test',thread_id='thread')


async def test_full_incremental_and_delisting(catalog):
    db,repo,inbox,root=catalog
    async def receive():
        return await sync.receive(db,inbox,root,permit=lambda:True)
    partial=send(inbox,2,scope='selected',version=2)
    with pytest.raises(ValueError,match='reference_snapshot_conflict'):
        await receive()
    send(inbox,1,ids=(1,2))
    assert (await receive())['activated']==2
    assert [x['version'] for x in (await page(repo))['items']]==[2,1]
    assert (await receive())['activated']==0
    send(inbox,3,ids=(2,))
    assert (await receive())['activated']==1
    assert [v['title'] for v in (await page(repo))['items']]==['Name2']
    assert partial.exists()


async def test_delivery_conflict_busy_and_disable(catalog):
    db,repo,inbox,root=catalog
    with pytest.raises(InvalidPackage,match='reference_disabled'):
        await sync.receive(db,inbox/'missing',root,permit=lambda:False)
    first=send(inbox,1)
    other=await asyncpg.connect(os.environ['REFERENCE_TEST_DSN'])
    try:
        await other.execute('SELECT pg_advisory_lock(67540412)')
        assert (await sync.receive(db,inbox,root,permit=lambda:True))['busy']
        assert not root.exists()
    finally:
        await other.close()
    link=inbox.parent/'link'
    link.symlink_to(inbox)
    with pytest.raises(InvalidPackage):
        await sync.receive(db,link,root,permit=lambda:True)
    await sync.receive(db,inbox,root,permit=lambda:True)
    before=await page(repo)
    bad=inbox/('2-'+'f'*64+'.zip')
    bad.symlink_to(first)
    with pytest.raises(InvalidPackage):
        await sync.receive(db,inbox,root,permit=lambda:True)
    bad.unlink()
    bad.write_bytes(first.read_bytes())
    with pytest.raises(InvalidPackage):
        await sync.receive(db,inbox,root,permit=lambda:True)
    bad.unlink()
    first.unlink()
    send(inbox,1,ids=(2,))
    with pytest.raises(ValueError,match='reference_snapshot_conflict'):
        await sync.receive(db,inbox,root,permit=lambda:True)
    assert before==await page(repo)


async def test_revoked_versions_and_shared_children(catalog):
    db,repo,inbox,root=catalog
    key=f'{1:032x}'
    send(inbox,1,shared=True)
    await sync.receive(db,inbox,root,permit=lambda:True)
    before=await page(repo)
    assert len(before['items'])==2
    assert await repo.revoke(key,1)
    assert not await repo.revoke(key,1)
    assert not (await page(repo))['items']
    with pytest.raises(ValueError,match='reference_cursor_stale'):
        await repo.resolve(snapshot_id=before['snapshot_id'],item_id=before['items'][0]['item_id'],version=1)
    bad=send(inbox,2,shared=True)
    with pytest.raises(ValueError,match='reference_version_revoked'):
        await sync.receive(db,inbox,root,permit=lambda:True)
    bad.unlink()
    send(inbox,3,shared=True,version=2)
    assert (await sync.receive(db,inbox,root,permit=lambda:True))['activated']==1
    assert len((await page(repo))['items'])==2
    assert not await repo.revoke(key,1)
    assert len((await page(repo))['items'])==2


async def test_revoke_before_first_delivery(catalog):
    db,repo,inbox,root=catalog
    assert await repo.revoke(f'{1:032x}',2)
    send(inbox,1)
    with pytest.raises(ValueError,match='reference_version_revoked'):
        await sync.receive(db,inbox,root,permit=lambda:True)
    assert not await repo.ready()


async def test_revocation_interrupts_stream_before_complete(catalog):
    from sandbox_harness.common.catalog.reference_client import ExportRequest
    from sandbox_harness.common.storage.objects import ObjectStore
    from sandbox_harness.services.reference_service.main import stream_object
    from sandbox_harness.services.reference_service.sync import stage
    from reference_packages_fixture import archive
    from types import SimpleNamespace
    db,repo,inbox,root=catalog
    package=archive([('library.json','{"kind":"character","slug":"sample"}'),
        ('files/manifest.json','{"schema_version":"template.character/v2","canonical_name":"sample","pack_id":"c"}'),
        ('files/video.mp4',os.urandom(600000))])
    meta,items=stage(export(inbox.parent,[('character',package)]),root)
    await repo.activate(meta['sha256'],42,'all',items,permit=lambda:True)
    item,=items
    member,=item['details']['media']
    request=ExportRequest(owner_id='o',thread_id='t',job_id='b'*32,generation=1,
        snapshot_id=meta['sha256'],item_id=item['item_id'],version=1,member_id=member['id'])
    content=stream_object(ObjectStore(root),item['sha256'],member,request,repo,
                          SimpleNamespace(visible=lambda _:True))
    assert len(await anext(content))==256*1024
    await repo.revoke(item['source_item_id'],1)
    with pytest.raises(RuntimeError,match='reference_export_revoked'):
        await anext(content)
    with pytest.raises(ValueError,match='reference_cursor_stale'):
        await repo.export_source(snapshot_id=meta['sha256'],item_id=item['item_id'],
                                 version=1,member_id=member['id'])
