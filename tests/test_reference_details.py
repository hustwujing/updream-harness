import json
from io import BytesIO
import pytest
from reference_packages_fixture import archive
from sandbox_harness.services.reference_service.details import describe_package
from sandbox_harness.services.reference_service.packages import InvalidPackage


def fixture(kind,meta,files):
    return BytesIO(archive([('library.json',json.dumps({'kind':kind})),
        ('files/manifest.json',json.dumps(meta)),
        *[('files/'+key,content) for key,content in files.items()]]))


def test_blueprint_with_two_variants_and_no_shot_list():
    data=fixture('blueprint',dict(schema_version='template.blueprint/v3',blueprint_id='demo',
        title='示例',slots=[dict(slot_id='a',role_name='背景',layer_kind='environment')],
        variants={'short':{},'long':{}},files={'timeline':'timeline.json'}),{
        'timeline.json':json.dumps({'variants':{'short':{'target_total_duration_ms':3000,'video_sequence':[{}]},
                                             'long':{'target_total_duration_ms':6000,'video_sequence':[{},{}]}}})})
    result=describe_package(data,'blueprint')
    assert [(r['id'],r['duration_ms'],r['segments']) for r in result['variants']]==[
        ('short',3000,1),('long',6000,2)]
    assert result['slots']==[dict(slot_id='a',role_name='背景',layer_kind='environment')]


def test_detail_hides_storage_and_prompts():
    data=fixture('character',dict(schema_version='template.character/v2',pack_id='demo',canonical_name='演员',
        views=[{'role_tag':'front','path':'private/head.png','cloud_asset_id':'private-key'}],
        prompt='private-prompt'),{'private/head.png':b'png','private/script.py':b'private'})
    result=describe_package(data,'character')
    assert len(result['media'])==1 and len(result['media'][0]['id'])==64
    assert 'private' not in json.dumps(result)
    with pytest.raises(InvalidPackage):
        describe_package(data,'blueprint')


def test_member_exports_exact_version_and_bytes(tmp_path):
    from sandbox_harness.common.storage.objects import ObjectStore
    from sandbox_harness.services.reference_service.details import extract_member
    objects=ObjectStore(tmp_path/'catalog')
    meta=dict(schema_version='template.character/v2',pack_id='demo',canonical_name='演员')
    first=fixture('character',meta,{'sample.png':b'one','preview.md':b'note'})
    second=fixture('character',meta,{'sample.png':b'two'})
    _,a=objects.put(first.getvalue())
    _,b=objects.put(second.getvalue())
    key=describe_package(first,'character')['media'][0]['id']
    with extract_member(objects,a,key,maximum=3) as stream:
        assert stream.read()==b'one'
    for digest,limit in [(b,3),(a,2)]:
        with pytest.raises(InvalidPackage):
            with extract_member(objects,digest,key,maximum=limit):
                pass


def test_only_worker_can_export(tmp_path):
    from fastapi.testclient import TestClient
    from unittest.mock import AsyncMock
    from test_reference_service import signed
    from sandbox_harness.services.reference_service.main import ServiceSettings,create_app
    import uuid
    gate=tmp_path/'switch'
    gate.write_text('on')
    settings=ServiceSettings(reference_enabled=True,reference_switch_file=gate,reference_owners='owner')
    keys={k:uuid.uuid4().hex for k in ('api','gateway','job-worker')}
    route='/internal/v1/materials/export'
    body=b'{}'
    repo=AsyncMock()
    with TestClient(create_app(settings,repo,keys,nonces=AsyncMock())) as http:
        for k in ('api','gateway'):
            assert http.post(route,content=body,headers=signed(k,body,keys[k],route)).status_code==403
        assert http.post(route,content=body,headers=signed('job-worker',body,keys['job-worker'],route)).status_code==422
        gate.write_text('off')
        assert http.post(route,content=body,headers=signed('job-worker',body,keys['job-worker'],route)).status_code==503
    repo.export_source.assert_not_awaited()


def test_timeline_facts_follow_variant_order_and_exact_local_members():
    shot1=dict(shot_id='x',title='开场',clip_path='private/one.mp4',present_slots=['hero'])
    shot2=dict(shot_id='y',title='结尾',clip_path='missing.mp4')
    seq=[{'shot_id':'x','target_duration_ms':2500},{'shot_id':'y','target_duration_ms':1500}]
    pack=fixture('blueprint',dict(schema_version='template.blueprint/v3',blueprint_id='id',title='演示',
        variants={'one':{},'two':{}},files={'timeline':'timeline.json','shots':'shots.json'}),{
        'timeline.json':json.dumps({'variants':{'one':{'video_sequence':seq},
            'two':{'video_sequence':seq[::-1]}}}),
        'shots.json':json.dumps({'shots':[shot1,shot2]}),'private/one.mp4':b'local'})
    detail=describe_package(pack,'blueprint')
    a,b=detail['variants']
    assert [x['id'] for x in a['shots']]==['x','y']
    assert [x['id'] for x in b['shots']]==['y','x']
    assert a['shots'][0]['media_id']==detail['media'][0]['id']
    assert a['shots'][0]['duration_ms']==2500 and a['shots'][0]['slots']==['hero']
    assert not a['shots'][1]['media_id']
    assert 'private' not in json.dumps(detail)


def test_cast_view_is_labeled_without_returning_private_reference():
    pack=fixture('character',dict(schema_version='template.character/v2',pack_id='demo',canonical_name='主角',
        views=[{'path':'front.png','role_tag':'正面','cloud_asset_id':'private'}],
        style_variants=[{'label':'冬装','views':[{'path':'winter.png','role_tag':'侧面'}]}]),
        {'front.png':b'a','winter.png':b'b'})
    detail=describe_package(pack,'character')
    assert [m['label'] for m in detail['media']]==['正面','冬装 · 侧面']
    assert 'private' not in json.dumps(detail)


def test_safe_preview_is_bounded_and_not_the_original(tmp_path):
    from PIL import Image
    from sandbox_harness.services.reference_service.sync import stage
    from sandbox_harness.common.storage.objects import ObjectStore
    from reference_packages_fixture import export
    image=BytesIO()
    Image.new('RGB',(900,450),'blue').save(image,format='PNG')
    package=fixture('character',dict(schema_version='template.character/v2',pack_id='demo',canonical_name='主角'),
                    {'view.png':image.getvalue(),'broken.jpg':b'bad'})
    _,items=stage(export(tmp_path,[('character',package.getvalue())]),tmp_path/'objects')
    item=items[0]
    assert len(item['previews'])==1
    member=item['details']['media'][0]
    assert member['preview'] and 'previews' not in item['details']
    data=ObjectStore(tmp_path/'objects').get(item['previews'][member['id']],maximum=256*1024)
    assert data!=image.getvalue()
    with Image.open(BytesIO(data)) as result:
        assert result.format=='JPEG' and result.size==(384,192)
