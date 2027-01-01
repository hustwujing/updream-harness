import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import pytest

from sandbox_harness.services.reference_service.packages import InvalidPackage, inspect_export, Limits


from reference_packages_fixture import archive,export,material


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


def test_shared_resources_are_searchable_individually_without_private_configuration(tmp_path):
    from sandbox_harness.services.reference_service.sync import stage
    packed=archive([
        ('library.json','{"kind":"shared","slug":"shared_assets"}'),
        ('files/styles.json','{"styles":[{"style_id":"oil","name":"油画","prompt_desc":"private"}]}'),
        ('files/editing_presets.json','{"presets":[{"preset_id":"walk","name":"漫步"}]}'),
        ('files/audio_sfx.json','{"items":[{"asset_id":"tap","name":"轻敲","cloud_asset_id":"private"}]}'),
        ('files/subtitles.json','{"styles":[{"style_id":"oil","name":"油画字幕"}]}')])
    _,items=stage(export(tmp_path,[('shared',packed)]),tmp_path/'store')
    assert {row['kind'] for row in items}=={'shared','style','preset','sound','subtitle'}
    assert len({row['item_id'] for row in items})==5
    assert 'private' not in json.dumps(items)
    assert len({row['source_item_id'] for row in items})==1
