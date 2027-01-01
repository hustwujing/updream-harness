import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import pytest

from sandbox_harness.services.reference_service.packages import InvalidPackage, inspect_export, Limits


def archive(entries):
    out = io.BytesIO()
    with ZipFile(out, 'w', compression=ZIP_DEFLATED) as z:
        for path, data in entries:
            z.writestr(path, data)
    return out.getvalue()


def material(kind='character', **changes):
    meta = dict(schema_version='template.character/v2', entry_type='单角色', pack_id='sample',
                canonical_name='角色一', visual_domain='2d', aliases=['别名'])
    if kind == 'blueprint':
        meta = dict(schema_version='template.blueprint/v3', blueprint_id='example', title='样片',
                    template_category='test', source_video_mode='none', sound_mode='none',
                    default_aspect_ratio='16:9', slots=[{'slot_id':'A'}], variants={'v1':{}})
    if kind == 'squad':
        meta.update(pack_id='team', entry_type='多人小队', member_pack_ids=['sample'])
    meta.update(changes)
    name = 'files/styles.json' if kind == 'shared' else 'files/manifest.json'
    return archive([('library.json', json.dumps(dict(kind=kind,slug='shared_assets' if kind=='shared' else 'sample'))),
                    (name,json.dumps(meta if kind!='shared' else {'styles':[]}))])


def export(tmp_path, items, *, header=None, change=None, extras=()):
    rows, entries = [], []
    for n,(kind, data) in enumerate(items,1):
        row = dict(path=f'{kind}/素材-{n}.zip', id=f'{n:032x}', version=1, title='示例',
                   kind=kind, size=len(data), sha256=hashlib.sha256(data).hexdigest())
        entries.append((row['path'],data))
        if change:
            change(row)
        rows.append(row)
    meta = dict(format='updream.material-export/v1', revision=42, scope='all', total=len(rows))
    meta.update(header or {})
    entries.append(('manifest.jsonl','\n'.join(json.dumps(v) for v in [meta,*rows])+'\n'))
    path = tmp_path/'materials.zip'
    path.write_bytes(archive([*entries,*extras]))
    return path


def test_full_snapshot_replay(tmp_path):
    types = ('blueprint','character','squad','shared')
    path = export(tmp_path,[(k,material(k)) for k in types])
    data = path.read_bytes()
    report = inspect_export(path)
    assert report == inspect_export(path)
    assert report['revision']==42 and report['counts']==dict.fromkeys(types,1)
    assert report['sha256']==hashlib.sha256(data).hexdigest()
    assert '角色一' not in json.dumps(report,ensure_ascii=False)
    assert path.read_bytes()==data and list(tmp_path.iterdir())==[path]


@pytest.mark.parametrize('bad',[{'version':True},{'sha256':'f'*64},{'size':1},{'id':'x'*32},
                                {'path':'../else.zip'},{'kind':'invalid'}])
def test_reject_bad_item(tmp_path,bad):
    with pytest.raises(InvalidPackage):
        inspect_export(export(tmp_path,[('character',material())], change=lambda row:row.update(bad)))


@pytest.mark.parametrize('bad',[{'total':True},{'total':2},{'scope':'delta'},{'revision':-1},{'format':'new'}])
def test_header(tmp_path,bad):
    with pytest.raises(InvalidPackage):
        inspect_export(export(tmp_path,[('character',material())],header=bad))


def test_member_boundaries(tmp_path):
    link=ZipInfo('files/alias')
    link.external_attr=0o120777 << 16
    for name in ('/outside','files/../escape','files/a\\b',link,'files/more.zip'):
        with pytest.raises(InvalidPackage):
            inspect_export(export(tmp_path,[('shared',archive([('library.json','{"kind":"shared","slug":"shared_assets"}'),(name,b'x')]))]))
    for meta in ({'files':{'persona':'missing.md'}},{'schema_version':'unsupported'}):
        with pytest.raises(InvalidPackage):
            inspect_export(export(tmp_path,[('character',material(**meta))]))
    with pytest.raises(InvalidPackage):
        inspect_export(export(tmp_path,[('character',material())],extras=[('unknown',b'x')]))
    with pytest.raises(InvalidPackage):
        inspect_export(export(tmp_path,[('character',material())]),limits=Limits(expanded=40))


def test_snapshot_scope_and_duplicate_ids(tmp_path):
    report=inspect_export(export(tmp_path,[('squad',material('squad'))]))
    assert report['unresolved_members']==1
    path = export(tmp_path,[('squad',material('squad'))],header={'scope':'selected'})
    assert inspect_export(path)['unresolved_members']==1
    with pytest.raises(InvalidPackage):
        inspect_export(export(tmp_path,[('character',material()),('character',material(pack_id='other'))],
                              change=lambda row:row.update(id='a'*32)))


def test_integrity_and_shared_objects(tmp_path):
    from sandbox_harness.services.reference_service.sync import stage
    path=export(tmp_path,[('character',material())])
    root=tmp_path/'store'
    report,items=stage(path,root)
    assert report['counts']=={'character':1}
    assert items[0]['aliases']==['别名']
    objects=[entry for entry in root.rglob('*') if entry.is_file()]
    assert len(objects)==1 and hashlib.sha256(objects[0].read_bytes()).hexdigest()==items[0]['sha256']
    assert stage(path,root)==(report,items)
    objects[0].chmod(0o600)
    objects[0].write_bytes(b'corrupt')
    with pytest.raises(InvalidPackage):
        stage(path,root)


def test_invalid_variants_and_names(tmp_path):
    for value in (None, [''], ['a']*300, 'alias'):
        with pytest.raises(InvalidPackage):
            inspect_export(export(tmp_path,[('character',material(aliases=value))]))
    report=inspect_export(export(tmp_path,[('blueprint',material('blueprint',variants={},slots=[],
        sound_mode=None,source_video_mode=None,default_aspect_ratio=None))]))
    assert report['counts']=={'blueprint':1}
    report=inspect_export(export(tmp_path,[('character',material(visual_domain=None,entry_type='custom'))]))
    assert report['counts']=={'character':1}
    with pytest.raises(InvalidPackage):
        inspect_export(export(tmp_path,[('character',archive([('library.json','{"kind":"character","kind":"shared"}')]))]))
