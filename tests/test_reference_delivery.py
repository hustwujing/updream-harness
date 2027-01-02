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


async def test_cloud_media_bound_to_active_version_only(catalog,monkeypatch):
    from test_reference_originals import fixtures,package,IMAGE
    from sandbox_harness.services.reference_service.main import member_chunks
    from sandbox_harness.common.storage.objects import ObjectStore
    db,repo,inbox,root=catalog
    data=fixtures()
    monkeypatch.setattr(sync.originals,'fetch',data.__getitem__)
    source=export(inbox.parent,[('character',package(data))],header={'revision':1})
    source.rename(inbox/f'1-{hashlib.sha256(source.read_bytes()).hexdigest()}.zip')
    assert (await sync.receive(db,inbox,root,permit=lambda:True))['activated']==1
    first=await page(repo)
    row,=first['items']
    selected=dict(snapshot_id=first['snapshot_id'],item_id=row['item_id'],version=row['version'])
    item=await repo.resolve(**selected)
    assert 'originals' not in item and 'original_ref' not in item['media'][0]
    member_id=item['media'][0]['id']
    digest,member=await repo.export_source(**selected,member_id=member_id)
    assert b''.join(member_chunks(ObjectStore(root),digest,member))==data[IMAGE]
    with pytest.raises(ValueError):
        await repo.export_source(**selected,member_id='0'*64)
    await repo.revoke(row['item_id'],1)
    with pytest.raises(ValueError):
        await repo.export_source(**selected,member_id=member_id)


async def test_item_revision_delivery_is_atomic_and_does_not_mix_version_domains(catalog):
    from sandbox_harness.services.reference_service.delivery import build
    db,repo,inbox,root=catalog
    source=inbox.parent/'originals'
    source.mkdir()
    key='a'*32
    payload=material('character',canonical_name='图册')
    (source/(key+'.zip')).write_bytes(payload)
    from io import BytesIO
    from zipfile import ZipFile
    with ZipFile(BytesIO(payload)) as z:
        size=z.getinfo('files/manifest.json').file_size
    row=dict(id=key,kind='character',revision=6,readiness='ready',size_bytes=size,file_count=1)
    first=dict(revision=9,total=1,counts={'character':1},items=[row])
    for changed in ({**first,'revision':10},{**first,'items':[dict(row,revision=7)]}):
        with pytest.raises(InvalidPackage):
            build(first,changed,source,inbox)
    for wrong in [dict(first,total=2,items=[row,row]),dict(first,items=[dict(row,size_bytes=0)]),
                  dict(first,counts={'character':2}), dict(first,items=[dict(row,revision=10)])]:
        with pytest.raises(InvalidPackage):
            build(wrong,wrong,source,inbox)
    assert not list(inbox.glob('*.zip'))
    delivered=build(first,first,source,inbox)
    assert delivered==build(first,first,source,inbox)
    assert (await sync.receive(db,inbox,root,permit=lambda:True))['activated']==1
    assert (await page(repo))['items'][0]['version']==6
    send(inbox,10)
    with pytest.raises(ValueError,match='reference_version_origin'):
        await sync.receive(db,inbox,root,permit=lambda:True)
    assert (await page(repo))['items'][0]['version']==6


async def test_catalog_delta_is_bound_to_base_and_removals_force_full(catalog):
    from sandbox_harness.services.reference_service.delivery import build
    from zipfile import ZipFile
    _,repo,inbox,root=catalog
    originals=inbox.parent/'packages'
    originals.mkdir()

    def entry(key,revision):
        name=f'{key:032x}'
        p=originals/(name+'.zip')
        p.write_bytes(material(pack_id='p'+str(key),canonical_name='角色'+str(key)+'v'+str(revision)))
        with ZipFile(p) as z:
            size=z.getinfo('files/manifest.json').file_size
        return dict(id=name,kind='character',revision=revision,size_bytes=size,file_count=1,readiness='ready')

    def receipt(revision,*items):
        return dict(revision=revision,total=len(items),counts={'character':len(items)},items=list(items))

    first,unchanged=entry(1,1),entry(2,1)
    initial=receipt(1,first,unchanged)
    base=build(initial,initial,originals,inbox).stem.split('-')[1]
    assert (await sync.receive(catalog[0],inbox,root,permit=lambda:True))['activated']==1
    update=receipt(2,entry(1,2),unchanged)
    wrong=build(update,update,originals,inbox,previous=dict(initial,snapshot_id='f'*64))
    with pytest.raises(ValueError,match='reference_base_changed'):
        await sync.receive(catalog[0],inbox,root,permit=lambda:True)
    wrong.rename(inbox.parent/'stale.zip')
    delta=build(update,update,originals,inbox,previous=dict(initial,snapshot_id=base))
    with ZipFile(delta) as z:
        assert len(z.infolist())==2
    assert (await sync.receive(catalog[0],inbox,root,permit=lambda:True))['activated']==1
    assert sorted(v['version'] for v in (await page(repo))['items'])==[1,2]
    reduced=receipt(3,unchanged)
    full=build(reduced,reduced,originals,inbox,previous=dict(update,snapshot_id=delta.stem.split('-')[1]))
    assert sync.inspect_export(full)['scope']=='all'
    assert (await sync.receive(catalog[0],inbox,root,permit=lambda:True))['activated']==1
    assert [v['version'] for v in (await page(repo))['items']]==[1]
