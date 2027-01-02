"""Only immutable, first-party character objects may supplement signed-off exports."""
import hashlib
from io import BytesIO
import json
import wave
import pytest
from PIL import Image

from reference_packages_fixture import export,material
from sandbox_harness.services.reference_service import sync
from sandbox_harness.services.reference_service.packages import InvalidPackage
from sandbox_harness.services.reference_service.main import member_chunks
from sandbox_harness.common.storage.objects import ObjectStore

IMAGE='https://i0.hdslb.com/bfs/updream/library/test.png'
VOICE='https://boss-shjd.biliapi.net/updream/aniforge/skill-assets/voices/voice.wav'


def fixtures():
    image=BytesIO()
    Image.new('RGB',(96,80),'blue').save(image,format='PNG')
    audio=BytesIO()
    with wave.open(audio,'wb') as out:
        out.setparams((1,2,32000,0,'NONE','NONE'))
        out.writeframes(bytes(64000))
    return {IMAGE:image.getvalue(),VOICE:audio.getvalue()}


def package(data):
    return material('character',views=[dict(role_tag='正面',cloud_asset_id=IMAGE,width=96,height=80,
        sha256=hashlib.sha256(data[IMAGE]).hexdigest(),mime='image/png')],
        preloaded_audio=[dict(audio_type='说话干声',cloud_asset_id=VOICE,channels=1,sample_rate_hz=32000,
                              duration_sec=1,sha256=hashlib.sha256(data[VOICE]).hexdigest())])


def test_cloud_staging_verifies_cache_and_member_access(tmp_path,monkeypatch):
    data=fixtures()
    calls=[]
    def read(url):
        calls.append(url)
        return data[url]
    monkeypatch.setattr(sync.originals,'fetch',read)
    src=export(tmp_path,[('character',package(data))])
    root=tmp_path/'objects'
    report,rows=sync.stage(src,root)
    assert calls==[IMAGE,VOICE]
    assert report['cloud_members']==2 and report['cloud_cached']==0
    report,rows=sync.stage(src,root)
    assert calls==[IMAGE,VOICE] and report['cloud_cached']==2
    assert IMAGE not in json.dumps(rows) and VOICE not in json.dumps(rows)
    image,audio=rows[0]['details']['media']
    assert image['preview'] and image['format']=='png' and audio['format']=='wav'
    assert audio['id'] not in rows[0]['previews']
    store=ObjectStore(root)
    for member,source in [(image,IMAGE),(audio,VOICE)]:
        ref=rows[0]['details']['originals'][member['id']]
        assert b''.join(member_chunks(store,rows[0]['sha256'],dict(member,original_ref=ref)))==data[source]
    store._path(hashlib.sha256(data[IMAGE]).hexdigest()).write_bytes(b'bad')
    with pytest.raises(InvalidPackage):
        sync.stage(src,root)
    assert len(calls)==2


@pytest.mark.parametrize('url',[
    'http://i0.hdslb.com/bfs/team/test.png','https://i0.hdslb.com.attacker.invalid/bfs/test.png',
    'https://i0.hdslb.com/bfs/../test.png',IMAGE+'?secret=1',IMAGE+'#user',
    'https://user@i0.hdslb.com/bfs/user/test.png','https://127.0.0.1/bfs/test.png',
    'https://boss-shjd.biliapi.net/not-library/a.wav'])
def test_invalid_reference_does_not_start_http(tmp_path,monkeypatch,url):
    monkeypatch.setattr(sync.originals,'fetch',lambda u:pytest.fail('foreign request'))
    src=export(tmp_path,[('character',material(views=[dict(cloud_asset_id=url,sha256='1'*64)]))])
    with pytest.raises(InvalidPackage):
        sync.stage(src,tmp_path/'objects')


def test_originals_hash_decode_and_switch(tmp_path,monkeypatch):
    data=fixtures()
    source=export(tmp_path,[('character',package(data))])
    monkeypatch.setattr(sync.originals,'fetch',lambda url:pytest.fail('switch off'))
    with pytest.raises(InvalidPackage,match='reference_disabled'):
        sync.stage(source,tmp_path/'objects',permit=lambda:False)
    monkeypatch.setattr(sync.originals,'fetch',lambda url:b'not image')
    with pytest.raises(InvalidPackage,match='reference_digest_mismatch'):
        sync.stage(source,tmp_path/'objects')
    data[IMAGE]=b'not image'
    source=export(tmp_path,[('character',package(data))])
    with pytest.raises(InvalidPackage,match='reference_original_invalid'):
        sync.stage(source,tmp_path/'objects')
