import os
import asyncio
import httpx
import pytest
import subprocess
from types import SimpleNamespace
from sandbox_harness.services.reference_service.video import VideoService,VideoError
from sandbox_harness.common.catalog.reference_client import VideoQuery,ClipSelection


def test_video_selection_is_exact():
    from pydantic import ValidationError
    for value in ['av0','https://example.com','bv123','AV-1','BVaaaa/../../','av1?p=2']:
        with pytest.raises(ValidationError):
            VideoQuery(video=value)
    with pytest.raises(ValidationError):
        ClipSelection(video='av42',cid=4,start_ms=1500,end_ms=1499)


def reader(tmp_path,monkeypatch):
    from sandbox_harness.services.reference_service import video
    calls=[]
    async def send(url,params,detail):
        calls.append(url)
        if url.endswith('detail'):
            return {'View':{'bvid':'BV13X4y1y7o9','aid':42,'title':'example','owner':{'name':'qa'},
                'pic':'https://i0.hdslb.com/cover.jpg','pages':[dict(page=1,cid=3,duration=2,part='first'),
                dict(page=2,cid=4,duration=2,part='second')]}}
        if url.endswith('pagelist'):
            return [dict(page=1,cid=3,duration=2),dict(page=2,cid=4,duration=2)]
        return {'aigc_material_map':{'4':{'download_url':'https://example.bilivideo.com/test.mp4'}}}
    monkeypatch.setattr(video,'station_json',send)
    return VideoService(1),calls


async def test_clip_silent_window_and_cache(tmp_path,monkeypatch):
    service,calls=reader(tmp_path,monkeypatch)
    video=tmp_path/'test.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=red:s=160x90:d=1',
        '-f','lavfi','-i','color=blue:s=160x90:d=1','-filter_complex','concat=n=2:v=1:a=0',
        '-threads','1',str(video)],check=True,timeout=20)
    async def source(url,target,bvid,selection,allowed):
        target.write_bytes(video.read_bytes())
    monkeypatch.setattr(service,'download',source)
    q=ClipSelection(video='av42',page=2,cid=4,start_ms=1000,end_ms=2000)
    info=await service.info(q)
    assert info.cid==4 and info.page==2 and info.part=='second'
    assert not any(path.endswith('/material') for path in calls)
    allow=lambda:True
    data,hit=await service.clip('owner','thread',q,allow)
    assert not hit and len(data)>300
    assert await service.clip('owner','thread',q,allow)==(data,True)
    assert not (await service.clip('owner','two',q,allow))[1]
    assert not (await service.clip('other','thread',q,allow))[1]
    assert not (await service.clip('owner','thread',q.model_copy(update={'start_ms':0,'end_ms':1000}),allow))[1]
    with pytest.raises(VideoError):await service.clip('owner','thread',q,lambda:False)
    with pytest.raises(VideoError):await service.clip('owner','thread',q.model_copy(update={'cid':3}),allow)
    with pytest.raises(VideoError):await service.clip('owner','thread',q.model_copy(update={'end_ms':4900}),allow)
    result=tmp_path/'out.mp4';result.write_bytes(data)
    import json
    details=json.loads(subprocess.check_output(['ffprobe','-v','error','-of','json','-show_streams',str(result)]))
    assert [v['codec_type'] for v in details['streams']]==['video']
    assert .9<=float(details['streams'][0]['duration'])<=1.1
    pixel=subprocess.check_output(['ffmpeg','-v','error','-i',str(result),'-frames:v','1','-vf','scale=1:1',
        '-pix_fmt','rgb24','-f','rawvideo','pipe:1'])
    assert pixel[2]>180 and pixel[0]<50


async def test_refused_clip_not_replayed(tmp_path,monkeypatch):
    service,calls=reader(tmp_path,monkeypatch)
    async def refuse(url,path,bvid,selection,allowed):raise VideoError('video_source_rejected')
    monkeypatch.setattr(service,'download',refuse)
    q=ClipSelection(video='av42',page=2,cid=4,start_ms=0,end_ms=1000)
    for _ in range(2):
        with pytest.raises(VideoError,match='video_source_rejected'):
            await service.clip('owner','thread',q,lambda:True)
    assert len([x for x in calls if x.endswith('/material')])==2


def test_public_covers_are_https_on_the_approved_origin_only():
    from sandbox_harness.services.reference_service.video import public_cover
    assert public_cover('http://i2.hdslb.com/bfs/cover.jpg?x=test')=='https://i2.hdslb.com/bfs/cover.jpg'
    assert public_cover('//i0.hdslb.com/image.jpg')=='https://i0.hdslb.com/image.jpg'
    for url in ('http://example.com/pic.jpg','https://i2.hdslb.com.invalid/pic.jpg',
                'http://foo@i2.hdslb.com/pic.jpg','http://127.0.0.1/a.jpg','data:abc',''):
        assert not public_cover(url)


@pytest.mark.parametrize('text,part,expected',[
    ('https://www.bilibili.com/video/av42?p=2',None,2),('BV13X4y1y7o9',1,1),
    ('https://m.bilibili.com/video/BV13X4y1y7o9/?p=3',3,3)])
def test_parse_public_video_identity(text,part,expected):
    import runpy
    from pathlib import Path
    cli=runpy.run_path(str(Path(__file__).parents[1]/'runtime/reference/reference_cli.py'))
    assert cli['video_identity'](text,part)['page']==expected
    with pytest.raises(ValueError):cli['video_identity']('https://www.bilibili.com/video/av42?p=2',1)
    with pytest.raises(ValueError):cli['video_identity']('https://example.com/video/av42',1)


@pytest.mark.parametrize('status,code',[
    (403,'video_source_rejected'),(409,'video_selection_changed'),
    (413,'video_preview_too_large'),(422,'video_preview_invalid'),
    (502,'reference_export_unavailable')])
async def test_clip_http_client_distinguishes_failure_stages(tmp_path,status,code):
    from sandbox_harness.common.catalog.reference_client import ClipRequest,ReferenceClient,ReferenceUnavailable
    from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
    flag=tmp_path/'enabled'
    flag.write_text('on')
    switch=ReferenceSwitch(reference_enabled=True,reference_owners='owner',reference_switch_file=flag,
        reference_search_limit=1,reference_search_backends='bilibili')
    class Blocked(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise AssertionError('discard error body')
            yield b''
    async def reply(req):
        return httpx.Response(status,stream=Blocked())
    client=ReferenceClient(switch,'job-worker','t'*32,transport=httpx.MockTransport(reply))
    request=ClipRequest(video='av42',page=2,cid=4,start_ms=0,end_ms=1000,owner_id='owner',
        thread_id='t',job_id='a'*32,generation=1)
    with pytest.raises(ReferenceUnavailable,match=code):
        async with client.export(request,1024):
            pytest.fail('no content on failure')


async def test_station_range_seek_and_late_index(tmp_path,monkeypatch):
    from sandbox_harness.services.reference_service import video
    src=tmp_path/'movie.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=640x360:rate=25:duration=14',
                    '-c:v','libx264','-threads','2','-g','25','-preset','ultrafast',str(src)],check=True)
    movie=src.read_bytes()
    ranges=[]
    async def transport(self,request):
        assert request.headers['referer']=='https://www.bilibili.com/video/BV13X4y1y7o9/'
        start,end=map(int,request.headers['range'][6:].split('-'))
        data=movie[start:end+1]
        ranges.append((start,len(data)))
        return httpx.Response(206,headers={'Content-Range':f'bytes {start}-{start+len(data)-1}/{len(movie)}'},
                              stream=httpx.ByteStream(data))
    monkeypatch.setattr(httpx.AsyncHTTPTransport,'handle_async_request',transport)
    from unittest.mock import AsyncMock
    monkeypatch.setattr(asyncio.get_running_loop(),'getaddrinfo',AsyncMock(return_value=[(0,0,0,'',('1.1.1.1',443))]))
    service=VideoService(1)
    part=ClipSelection(video='av42',cid=4,start_ms=8100,end_ms=9850)
    target=tmp_path/'source'
    await service.download('https://example.bilivideo.com/test.mp4',target,'BV13X4y1y7o9',part,lambda:True)
    assert 0<sum(n for _,n in ranges)<len(movie)
    assert len({start for start,n in ranges})==len(ranges)
    assert await video.render(target,tmp_path/'out.mp4',part)


@pytest.mark.parametrize('status,reason',[(403,'video_source_rejected'),(503,'video_unavailable'),(206,'video_range_invalid')])
async def test_range_failure_releases_slot(tmp_path,monkeypatch,status,reason):
    class NeverRead(httpx.AsyncByteStream):
        async def aclose(self):
            async with service.slots.acquire('range'):
                pass
        async def __aiter__(self):
            raise AssertionError('unexpected body')
            yield b''
    async def transport(self,request):
        return httpx.Response(status,headers={'Content-Range':'bytes 9-14/20'},stream=NeverRead())
    monkeypatch.setattr(httpx.AsyncHTTPTransport,'handle_async_request',transport)
    from unittest.mock import AsyncMock
    monkeypatch.setattr(asyncio.get_running_loop(),'getaddrinfo',AsyncMock(return_value=[(0,0,0,'',('1.1.1.1',443))]))
    service=VideoService(1)
    part=ClipSelection(video='av42',cid=4,start_ms=0,end_ms=1000)
    with pytest.raises(VideoError,match=reason):
        await service.download('https://example.bilivideo.com/test.mp4',tmp_path/'new','BV13X4y1y7o9',part,lambda:True)
    async with service.slots.acquire('download'):
        pass
