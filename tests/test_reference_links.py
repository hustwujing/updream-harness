import hashlib
from io import BytesIO
import json
from pathlib import Path
import subprocess
import uuid
import wave

import httpx
from PIL import Image
import pytest

from runtime.reference import reference_links as links


@pytest.fixture
def workspace(tmp_path,monkeypatch):
    def allocate(role,suffix):
        directory=tmp_path/('tmp' if role=='temporary' else 'project/work')
        directory.mkdir(exist_ok=True,parents=True)
        return directory/(uuid.uuid4().hex+suffix)
    monkeypatch.setattr(links,'WORKSPACE',tmp_path)
    monkeypatch.setattr(links,'allocate',allocate)
    return tmp_path


@pytest.mark.parametrize('url',[
    'http://public.example/post','file:///etc/hosts','https://127.0.0.1/x',
    'https://[::1]/','https://user:private@www.example.com/x','https://localhost/x',
    'https://internal/x','https://name.local/','https://example.internal/',
    'https://www.example.com:8080/test','https://www.example.com/\\bad','https://0x7f000001/',
    'https://www.example.com/\nprivate','https://api.internal.example.org/'])
def test_only_public_https_urls(url):
    with pytest.raises(links.LinkError):
        links.public_url(url)


async def test_short_link_to_note_strips_query_does_not_fetch_embeds(workspace):
    key='68afab12000000001aa19ced'
    calls=[]
    async def reply(req):
        calls.append(req)
        assert 'cookie' not in req.headers and 'authorization' not in req.headers
        if len(calls)==1:
            return httpx.Response(302,headers={'location':'https://www.xiaohongshu.com/explore/'+key+'?private=yes',
                                               'set-cookie':'session=secret'})
        return httpx.Response(200,headers={'content-type':'text/html; charset=UTF-8'},
            content=b'<html><head><title>Blue &amp; White</title></head><video src="https://example.org/other.mp4"/>')
    result=await links.obtain('https://xhslink.com/a?secret=anything',transport=httpx.MockTransport(reply))
    assert result['platform']=='xiaohongshu' and result['kind']=='page' and result['redirects']==1
    assert result['resource_id']==key and result['title']=='Blue & White'
    assert result['media_verified'] is False and 'path' not in result and len(calls)==2
    assert 'private' not in json.dumps(result) and 'secret' not in json.dumps(result)


@pytest.mark.parametrize('status',[301,302,401,403,429,500])
async def test_rejected_or_invalid_redirect_never_reads_body(workspace,status):
    requests=[]
    class Unavailable(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise AssertionError('unexpected_read')
            yield b''
    async def reply(req):
        requests.append(1)
        return httpx.Response(status,headers={'location':'https://127.0.0.1/test'},stream=Unavailable())
    with pytest.raises(links.LinkError):
        await links.obtain('https://www.example.org/test',transport=httpx.MockTransport(reply))
    assert requests==[1]


def test_missing_proxy_and_cli_errors_are_redacted(monkeypatch,capsys):
    monkeypatch.delenv('HTTPS_PROXY',raising=False)
    monkeypatch.delenv('https_proxy',raising=False)
    assert links.main(['--url','https://example.org/a?secret=yes'])==1
    assert links.main(['--bad','https://example.org/a?secret=yes'])==1
    output=capsys.readouterr()
    assert not output.err and 'secret' not in output.out and 'example.org' not in output.out


def transport(data,mime):
    async def reply(req):
        return httpx.Response(200,headers={'content-type':mime},content=data)
    return httpx.MockTransport(reply)


async def test_image_receipt_reuse_and_digest_fencing(workspace):
    image=BytesIO()
    Image.new('RGB',(120,90),'orange').save(image,'PNG')
    data=image.getvalue()
    info=await links.obtain('https://example.org/a',transport=transport(data,'image/png'))
    path=Path(info['path'])
    assert info['width']==120 and info['height']==90 and info['kind']=='image' and info['media_verified']
    assert info['sha256']==hashlib.sha256(data).hexdigest() and path.read_bytes()==data
    cached=await links.obtain(reuse=path,sha256=info['sha256'])
    assert cached['reused'] and cached['path']==info['path']
    link=path.with_name('alias.png')
    link.symlink_to(path)
    with pytest.raises(links.LinkError):await links.obtain(reuse=link,sha256=info['sha256'])
    link.unlink()
    link.hardlink_to(path)
    with pytest.raises(links.LinkError):await links.obtain(reuse=path,sha256=info['sha256'])
    link.unlink()
    path.write_bytes(b'changed')
    with pytest.raises(links.LinkError):await links.obtain(reuse=path,sha256=info['sha256'])


async def test_bad_or_oversized_media_fails_without_publish(workspace,monkeypatch):
    monkeypatch.setattr(links,'MAX_BYTES',128)
    for data in (b'bad image',b'abc'*128):
        with pytest.raises(links.LinkError):
            await links.obtain('https://example.org/a',transport=transport(data,'image/png'))
    assert not list((workspace/'tmp').glob('*')) and not list((workspace/'project/work').glob('*'))


async def test_video_window_and_audio_validation(workspace):
    source=workspace/'input.mp4'
    subprocess.run(['ffmpeg','-v','error','-nostdin','-f','lavfi','-i','color=red:s=160x90:d=1',
        '-f','lavfi','-i','color=blue:s=160x90:d=1','-filter_complex','concat=n=2:v=1:a=0',
        '-threads','1',str(source)],check=True,timeout=10)
    info=await links.obtain('https://example.org/a',transport=transport(source.read_bytes(),'video/mp4'))
    assert info['kind']=='video' and info['duration_seconds']==pytest.approx(2,.04)
    clip=await links.obtain(reuse=Path(info['path']),sha256=info['sha256'],start=1,end=2)
    assert clip['kind']=='video' and not clip['has_audio'] and clip['duration_seconds']==pytest.approx(1,.06)
    pixel=subprocess.check_output(['ffmpeg','-v','error','-i',clip['path'],'-frames:v','1','-vf','scale=1:1',
                                   '-f','rawvideo','-pix_fmt','rgb24','pipe:1'],timeout=10)
    assert pixel[2]>210 and pixel[0]<30
    with pytest.raises(links.LinkError):
        await links.obtain(reuse=Path(info['path']),sha256=info['sha256'],start=10,end=11)
    audio=BytesIO()
    with wave.open(audio,'wb') as stream:
        stream.setparams((1,2,8000,8000,'NONE','NONE'));stream.writeframes(bytes(16000))
    sound=await links.obtain('https://example.org/audio',transport=transport(audio.getvalue(),'audio/wav'))
    assert sound['kind']=='audio' and sound['duration_seconds']==pytest.approx(1,.01)


async def test_explicit_proxy_does_not_bypass_on_no_proxy(workspace,monkeypatch):
    import asyncio
    observed=[]
    async def proxy(reader,writer):
        try:
            headers=await reader.readuntil(b'\r\n\r\n')
            observed.append((headers.startswith(b'CONNECT www.example.org:443 HTTP/1.1'),
                             b'proxy-authorization: basic' in headers.lower(),
                             b'private-query' in headers))
            writer.write(b'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n')
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
    server=await asyncio.start_server(proxy,'127.0.0.1',0)
    try:
        port=server.sockets[0].getsockname()[1]
        monkeypatch.setenv('NO_PROXY','*')
        monkeypatch.setenv('HARNESS_GATEWAY_URL','http://127.0.0.1:41000')
        monkeypatch.setenv('HTTPS_PROXY',f'http://turn:test-only@127.0.0.1:{port}')
        with pytest.raises(links.LinkError,match='reference_proxy_unavailable'):
            links.proxy_url()
        monkeypatch.setenv('HTTPS_PROXY',f'http://test-only:turn@127.0.0.1:{port}')
        with pytest.raises(links.LinkError,match='reference_link_denied'):
            await links.obtain('https://www.example.org/media?q=private-query')
        assert observed==[(True,True,False)]
    finally:
        server.close()
        await server.wait_closed()


async def test_page_title_has_no_private_url_or_token(workspace):
    body=b'<html><title>https://example.org/a?token=secret</title></html>'
    page=await links.obtain('https://www.douyin.com/video/12345?private=value',transport=transport(body,'text/html'))
    assert page==dict(kind='page',media_verified=False,platform='douyin',host='www.iesdouyin.com',
                      redirects=0,resource_id='12345')


async def test_timeouts_report_bounded_error(workspace):
    async def handler(req):
        raise httpx.ReadTimeout('private-message')
    with pytest.raises(links.LinkError,match='reference_link_timeout'):
        await links.obtain('https://example.org/media',transport=httpx.MockTransport(handler))


@pytest.mark.parametrize('data,mime,valid',[
    (b'<title>Station</title>', 'text/html',True),
    (b'<title>Station</title>'+b'x'*2_000_000,'text/html',True),
    (b'invalid','text/html',False),
    (b'<title>Station</title>', 'video/mp4',False),
],ids=['html','large','bad-gzip','compressed-video'])
async def test_short_link_gzip_page_bounded(workspace,data,mime,valid):
    import gzip
    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            raw=gzip.compress(data) if data!=b'invalid' else data
            yield raw[:5]
            yield raw[5:]
    async def reply(req):
        if req.url.host=='b23.tv':
            return httpx.Response(302,headers={'location':'https://www.bilibili.com/video/av80433022'})
        return httpx.Response(200,headers={'content-type':mime,'content-encoding':'gzip'},stream=Body())
    call=links.obtain('https://b23.tv/a',transport=httpx.MockTransport(reply))
    if valid:
        result=await call
        assert result['resource_id']=='av80433022' and result['title']=='Station'
        assert result['redirects']==1 and result['media_verified'] is False
    else:
        with pytest.raises(links.LinkError,match='reference_encoding_unavailable'):
            await call


@pytest.mark.parametrize('platform,ident,base,cdn',[
 ('douyin','81234567890','https://www.douyin.com/video/','v.example.douyinvod.com'),
 ('xiaohongshu','ab12'*6,'https://www.xiaohongshu.com/explore/','cdn.xhscdn.com')])
async def test_selected_social_page_metadata_and_confirmed_media(workspace,platform,ident,base,cdn):
    image=BytesIO()
    Image.new('RGB',(48,32),'blue').save(image,'PNG')
    calls=[]
    async def reply(req):
        calls.append(req.url.host)
        if req.url.host==cdn:
            return httpx.Response(200,content=image.getvalue(),headers={'content-type':'image/png'})
        row={'@type':'VideoObject','identifier':ident,'name':'paper','author':{'name':'artist'},
             'contentUrl':f'https://{cdn}/movie.mp4?secret=1','thumbnailUrl':f'https://{cdn}/frame.png?secret=2'}
        return httpx.Response(200,content='<script type="application/ld+json">'+json.dumps(row)+'</script>',
                              headers={'content-type':'text/html'})
    meta=await links.obtain(base+ident,transport=httpx.MockTransport(reply))
    assert len(calls)==1 and meta['title']=='paper' and meta['author']=='artist'
    assert meta['video_available'] and not meta['media_verified'] and 'secret' not in json.dumps(meta)
    receipt=await links.obtain(base+ident,media='cover',transport=httpx.MockTransport(reply))
    assert receipt['kind']=='image' and receipt['resource_id']==ident and receipt['width']==48
    assert len(calls)==3 and 'secret' not in json.dumps(receipt)
    with pytest.raises(links.LinkError):
        await links.obtain(base+ident,media='video',transport=httpx.MockTransport(reply))


async def test_selected_note_gallery_refresh_exact_identity(workspace):
    ident='abcd'*6
    url='https://www.xiaohongshu.com/explore/'+ident
    image=BytesIO()
    Image.new('RGB',(34,24),'green').save(image,'PNG')
    calls=[]
    async def reply(req):
        calls.append(req.url.path)
        if req.url.host=='www.xiaohongshu.com':
            images=[{'urlDefault':'https://i.xhscdn.com/one'},
                    {'urlDefault':'https://i.xhscdn.com/'+('expired' if len(calls)==1 else 'renewed')}]
            data={'note':{'noteDetailMap':{ident:{'note':{'noteId':ident,'imageList':images}}}}}
            return httpx.Response(200,text='<script>window.__INITIAL_STATE__='+json.dumps(data)+'</script>',
                                  headers={'content-type':'text/html'})
        if req.url.path=='/expired':return httpx.Response(410)
        return httpx.Response(200,content=image.getvalue(),headers={'content-type':'image/png'})
    result=await links.obtain(url,media='image',item=2,transport=httpx.MockTransport(reply))
    assert result['refreshed'] and result['width']==34 and calls[1::2]==['/expired','/renewed']


@pytest.mark.parametrize('status',[403,500])
async def test_public_video_never_retries_denials(workspace,status):
    calls=[]
    async def reply(req):
        calls.append(1)
        if len(calls)>1:return httpx.Response(status)
        data={'aweme_id':'123456','video':{'play_addr':{'url_list':['https://v.douyinvod.com/test']}}}
        return httpx.Response(200,text='<script type="application/json">'+json.dumps(data)+'</script>',
                              headers={'content-type':'text/html'})
    with pytest.raises(links.LinkError):
        await links.obtain('https://www.douyin.com/video/123456',media='video',transport=httpx.MockTransport(reply))
    assert len(calls)==2


@pytest.mark.parametrize('ident,host',[('123457','v.douyinvod.com'),('123456','douyinvod.com.evil.com')])
async def test_never_read_recommended_item_or_foreign_cdn(workspace,ident,host):
    calls=[]
    async def reply(req):
        calls.append(1)
        data={'aweme_id':ident,'video':{'play_addr':{'url_list':['https://'+host+'/test']}}}
        return httpx.Response(200,text='<script type="application/json">'+json.dumps(data)+'</script>',
                              headers={'content-type':'text/html'})
    with pytest.raises(links.LinkError):
        await links.obtain('https://www.douyin.com/video/123456',media='video',transport=httpx.MockTransport(reply))
    assert len(calls)==1


@pytest.mark.parametrize('platform',['douyin','xiaohongshu'])
async def test_public_video_to_verified_clip_and_reuse(workspace,platform):
    movie=workspace/'clip.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=green:s=160x90:d=3',
                    '-threads','1',str(movie)],check=True,timeout=10)
    if platform=='douyin':
        url='https://www.douyin.com/video/1234567'
        metadata={'aweme_id':'1234567','video':{'play_addr':{'url_list':['https://v.douyinvod.com/video.mp4']}}}
    else:
        note='ac1f'*6
        url='https://www.xiaohongshu.com/explore/'+note
        metadata={'noteId':note,'video':{'media':{'stream':{'h264':[{'masterUrl':'https://v.xhscdn.com/a.mp4'}]}}}}
    calls=[]
    async def reply(request):
        calls.append(1)
        if len(calls)==1:
            return httpx.Response(200,headers={'content-type':'text/html'},
                text='<script type="application/json">'+json.dumps(metadata)+'</script>')
        return httpx.Response(200,headers={'content-type':'video/mp4'},content=movie.read_bytes())
    result=await links.obtain(url,media='video',start=1,end=2,transport=httpx.MockTransport(reply))
    assert result['media_verified'] and result['duration_seconds']==pytest.approx(1,.05)
    reused=await links.obtain(reuse=Path(result['path']),sha256=result['sha256'])
    assert reused['reused'] and len(calls)==2


async def test_mobile_douyin_keeps_watermarked_video_and_query_private(workspace):
    video=workspace/'test.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=red:s=160x90:d=2',
                    '-threads','1',str(video)],check=True,timeout=15)
    activity=[]
    async def reply(req):
        activity.append(req.url.host)
        assert 'cookie' not in req.headers and 'authorization' not in req.headers
        if len(activity)==1:
            assert str(req.url)=='https://www.iesdouyin.com/share/video/1234567/'
            assert 'Mobile' in req.headers['user-agent']
            data={'loaderData':{'video':{'videoInfoRes':{'item_list':[{
                'aweme_id':'1234567','desc':'红色方块','author':{'nickname':'作者'},
                'video':{'play_addr':{'url_list':['https://aweme.snssdk.com/aweme/v1/playwm/?video_id=opaque']}}
                }]}}}}
            return httpx.Response(200,headers={'content-type':'text/html'},
                text='<script>window._ROUTER_DATA = '+json.dumps(data)+';</script>')
        if len(activity)==2:
            assert req.url.path=='/aweme/v1/playwm/' and req.url.query==b'video_id=opaque'
            return httpx.Response(302,headers={'location':'https://v.douyinvod.com/object?temporary=private'})
        assert req.url.query==b'temporary=private'
        return httpx.Response(200,headers={'content-type':'video/mp4'},content=video.read_bytes())
    result=await links.obtain('https://www.douyin.com/video/1234567?ref=unused',media='video',
                              transport=httpx.MockTransport(reply),start=0,end=1)
    assert result['media_verified'] and result['resource_id']=='1234567' and result['author']=='作者'
    assert result['duration_seconds']==pytest.approx(1,.05)
    assert 'private' not in json.dumps(result) and 'opaque' not in json.dumps(result)
    assert activity==['www.iesdouyin.com','aweme.snssdk.com','v.douyinvod.com']


@pytest.mark.parametrize('url',[
 'https://aweme.snssdk.com/account/', 'https://unrelated.snssdk.com/aweme/v1/playwm/',
 'https://aweme.snssdk.com.evil.example/aweme/v1/playwm/', 'http://aweme.snssdk.com/aweme/v1/playwm/',
 'https://aweme.snssdk.com/aweme/v1/play/', 'https://user@aweme.snssdk.com/aweme/v1/playwm/'])
def test_unrelated_play_routes_are_not_media(url):
    assert not links.approved('douyin',url)


async def test_share_url_binds_first_work_before_following_redirects(workspace):
    calls=[]
    async def reply(req):
        calls.append(1)
        if len(calls)==1:
            return httpx.Response(302,headers={'location':'https://www.douyin.com/video/1'})
        if len(calls)==2:
            return httpx.Response(302,headers={'location':'https://www.douyin.com/video/2'})
        pytest.fail('must stop when identity changes')
    with pytest.raises(links.LinkError,match='reference_post_changed'):
        await links.obtain('https://v.douyin.com/share/',transport=httpx.MockTransport(reply))
    assert len(calls)==2


@pytest.mark.parametrize('path,reason',[('/404','reference_post_unavailable'),('/login','reference_login_required'),
                                       ('/passport/signin','reference_login_required'),
                                       ('https://example.org/a','reference_redirect_invalid')])
async def test_unavailable_note_redirect_stops_before_unrelated_page(workspace,path,reason):
    calls=[]
    async def reply(req):
        calls.append(1)
        assert len(calls)==1
        return httpx.Response(302,headers={'location':path})
    with pytest.raises(links.LinkError,match=reason):
        await links.obtain('https://www.xiaohongshu.com/explore/'+'ac'*12,transport=httpx.MockTransport(reply))


async def test_share_note_literal_nulls_and_exact_gallery(workspace):
    key='ce'*12
    img=BytesIO()
    Image.new('RGB',(56,28),'yellow').save(img,'PNG')
    async def reply(req):
        assert req.url.scheme=='https'
        if req.url.host=='xhslink.com':
            return httpx.Response(302,headers={'location':f'https://www.xiaohongshu.com/discovery/item/{key}?share=private'})
        if req.url.host=='www.xiaohongshu.com':
            assert req.url.query==b'share=private'
            data={'note':{'noteDetailMap':{key:{'note':{'noteId':key,'title':'test undefined text',
                'optional':None,'imageList':[{'urlDefault':'https://i.xhscdn.com/file'}]}}}}}
            return httpx.Response(200,headers={'content-type':'text/html'},
                text='<script>window.__INITIAL_STATE__='+json.dumps(data).replace('null','undefined')+'</script>')
        assert not req.url.query
        return httpx.Response(200,content=img.getvalue(),headers={'content-type':'image/png'})
    v=await links.obtain('http://xhslink.com/o/abcd',media='image',transport=httpx.MockTransport(reply))
    assert v['resource_id']==key and v['title']=='test undefined text' and v['width']==56
    assert 'private' not in json.dumps(v)


async def test_note_map_requires_the_exact_work_and_keeps_other_posts_separate(workspace):
    key='ce'*12
    body={'note':{'noteDetailMap':{
        'aa'*12:{'note':{'title':'other','video':{'media':{'stream':{'h264':[{'masterUrl':'https://v.xhscdn.com/other'}]}}}}},
        key:{'note':{'title':'selected','imageList':[{'urlDefault':'https://i.xhscdn.com/one'}]}}}}}
    async def read():
        page=('<script>window.__INITIAL_STATE__='+json.dumps(body)+'</script>').encode()
        return await links.obtain('https://www.xiaohongshu.com/explore/'+key,transport=transport(page,'text/html'))
    result=await read()
    assert result['title']=='selected' and result['available_images']==[1] and not result['video_available']
    body['note']['noteDetailMap'][key]['note']['noteId']='aa'*12
    assert 'available_images' not in await read()


async def test_partial_nested_post_cannot_supply_video_for_requested_work(workspace):
    key='ce'*12
    data={'note':{'noteDetailMap':{key:{'note':{'noteId':key,'title':'selected'}}}},
          'related':[{'noteId':key,'video':{'media':{'stream':{'h264':[{'masterUrl':'https://v.xhscdn.com/other'}]}}}}]}
    body=('<script>window.__INITIAL_STATE__='+json.dumps(data)+'</script>').encode()
    result=await links.obtain('https://www.xiaohongshu.com/explore/'+key,transport=transport(body,'text/html'))
    assert result['title']=='selected' and not result.get('video_available')


async def test_web_page_candidates_are_explicit_stable_and_redacted(workspace):
    requests=[]
    pic=BytesIO()
    Image.new('RGB',(800,600),'green').save(pic,'PNG')
    async def reply(req):
        requests.append(req.url.host)
        if req.url.host=='cdn.example.org':
            assert req.url.path=='/main.png' and req.url.query==b'v=private'
            return httpx.Response(200,headers={'content-type':'image/png'},content=pic.getvalue())
        tags=['<img width="1" height="1" src="/pixel.gif">',
              '<img alt="Mountains" data-original="//cdn.example.org/main.png?v=private" src="small.png">',
              '<img srcset="/wide.jpg 1200w, /mid.jpg 600w" src="low.jpg">',
              '<img src="http://127.0.0.1/no.jpg"><img src="data:image/svg+xml,blocked">',
              '<meta property="og:image" content="https://cdn.example.org/main.png?v=private">',
              '<a href="original.jpeg">Download</a>']
        if len(requests)>1:tags.reverse()
        return httpx.Response(200,headers={'content-type':'text/html'},text=''.join(tags))
    url='https://page.example.org/story/index.html'
    result=await links.obtain(url,transport=httpx.MockTransport(reply))
    assert len(requests)==1 and not result['media_verified']
    candidates=result['images']
    assert len(candidates)==3 and 'private' not in json.dumps(result)
    image=next(x for x in candidates if x['host']=='cdn.example.org')
    assert image['alt']=='Mountains' and len(image['id'])==64
    assert any(v.get('width_hint')==1200 for v in candidates)
    out=await links.obtain(url,image_id=image['id'],transport=httpx.MockTransport(reply))
    assert out['width']==800 and out['height']==600 and out['selected_image']==image['id']
    assert requests==['page.example.org','page.example.org','cdn.example.org']
    assert 'private' not in json.dumps(out)


async def test_web_image_rejects_replacement_and_foreign_page(workspace):
    paths=[]
    async def reply(req):
        paths.append(req.url.path)
        path='new.jpg' if len(paths)>2 else 'original.jpg'
        return httpx.Response(200,headers={'content-type':'text/html'},text=f'<img src="/{path}">')
    async def read(path,**opts):
        return await links.obtain('https://example.org'+path,transport=httpx.MockTransport(reply),**opts)
    result=await read('/one')
    item=result['images'][0]['id']
    for route in ['/two','/one']:
        with pytest.raises(links.LinkError,match='reference_image_changed'):
            await read(route,image_id=item)
    assert paths==['/one','/two','/one']


@pytest.mark.parametrize('status,code',[(403,'reference_link_denied'),(500,'reference_link_unavailable'),(200,'reference_image_invalid')])
async def test_web_image_no_fallback_or_html_publication(workspace,status,code):
    calls=[]
    async def reply(req):
        calls.append(req.url.path)
        if req.url.path=='/page':
            return httpx.Response(200,headers={'content-type':'text/html'},text='<img src="/a.jpg"><img src="/b.jpg">')
        return httpx.Response(status,headers={'content-type':'text/html'},text='redirect to login')
    url='https://example.org/page'
    result=await links.obtain(url,transport=httpx.MockTransport(reply))
    with pytest.raises(links.LinkError,match=code):
        await links.obtain(url,image_id=result['images'][0]['id'],transport=httpx.MockTransport(reply))
    assert calls==['/page','/page','/a.jpg']
    assert not (workspace/'project/work').exists()


def test_pasted_mobile_share_must_have_one_official_link():
    assert links.share_text('小红书 笔记 http://xhslink.cn/o/Abc1234567 复制后打开')=='http://xhslink.cn/o/Abc1234567'
    assert links.share_text('分享 https://www.xiaohongshu.com/explore/'+'a'*24+'?k=secret&b=1。').endswith('?k=secret&b=1')
    for s in ['分享 https://xhslink.com.evil.org/a/x', '两个 https://xhslink.cn/o/abcd https://xhslink.cn/o/efgh']:
        with pytest.raises(links.LinkError):links.share_text(s)


async def test_rednote_official_localized_path_keeps_note_identity(workspace):
    key='ab'*12
    data={'note':{'noteDetailMap':{key:{'note':{'title':'test','imageList':[{'urlDefault':'https://i.xhscdn.com/test.jpg'}]}}}}}
    body=('<script>window.__INITIAL_STATE__='+json.dumps(data)+'</script>').encode()
    result=await links.obtain('https://www.rednote.com/en/discovery/item/'+key,transport=transport(body,'text/html'))
    assert result['platform']=='xiaohongshu' and result['resource_id']==key and result['available_images']==[1]
    assert 'images' not in result


async def test_page_images_prefer_article_photo_over_other_story_thumbnails(workspace):
    body=('<a href="other.html"><img width="150" alt="photo" src="elsewhere.jpg"></a>'
          '<img src="icon.png" width="94"><p><img src="photo.jpg"></p>').encode()
    meta=await links.obtain('https://example.org/story/',transport=transport(body,'text/html'))
    first=meta['images'][0]
    assert first['context']=='body'
    assert first['id']==hashlib.sha256(b'https://example.org/story/\0https://example.org/story/photo.jpg').hexdigest()
    assert any(v.get('context')=='linked' for v in meta['images'])


@pytest.mark.parametrize('attrs',['hidden','HIDDEN=""','STYLE="DISPLAY: none"',
                                   'style="color:red;display : none !important;"'])
async def test_invisible_teaser_does_not_displace_article_photo(workspace,attrs):
    body=(f'<img src="/small.jpg" title="thumbnail" {attrs}>'
          '<article><header><i>Title</i><img src="/logo.jpg"></header>'
          '<figure><span></span><img src="/mountain.jpg"><figcaption>日出时的山峰</figcaption>'
          '</figure></article><img src="/other.jpg">').encode()
    result=await links.obtain('https://example.org/story',transport=transport(body,'text/html'))
    options=result['images']
    assert len(options)==3 and options[0]['context']=='body'
    assert options[0]['nearby_text']=='日出时的山峰'
    assert options[-1]['context']=='linked' and 'context' not in options[1]


async def test_photo_nearby_text_is_bounded_and_does_not_cross_content(workspace):
    html=('<p><img src="/one.jpg"></p><p>湖面与石桥</p>'
          '<p><img src="/two.jpg"></p><p><a href="/other">推荐</a></p>'
          '<p><img src="/three.jpg"><img src="/four.jpg"></p><p>另一张照片</p>'
          '<p><img src="/five.jpg"></p><script>secret</script>unrelated'
          '<p><img src="/six.jpg"></p><p>https://example.org/a?token=secret</p>').encode()
    result=await links.obtain('https://example.org/article',transport=transport(html,'text/html'))
    assert [v.get('nearby_text') for v in result['images']]==['湖面与石桥',None,None,'另一张照片',None,None]
    assert 'secret' not in json.dumps(result)


def video_article(ident='20260101A1234567',location='http://puui.qpic.cn/media/test/cover/640',suffix=';'):
    data={'article_id':ident,'originAttribute':{
          'VIDEO_0':{'img':location,'width':640,'height':360,'playurl':'https://example.org/private.mp4'},
          'OTHER_0':{'img':'https://puui.qpic.cn/unrelated'}}}
    return ('<meta property="og:image" content="/small.jpg">'
            '<script>window.DATA = '+json.dumps(data)+suffix+'</script>').encode()


async def test_video_cover_bound_to_article_and_explicitly_selected(workspace):
    page='https://news.qq.com/rain/a/20260101A1234567'
    calls=[]
    async def reply(req):
        calls.append(str(req.url))
        if req.url.host=='news.qq.com':
            return httpx.Response(200,headers={'content-type':'text/html'},content=video_article())
        assert str(req.url)=='https://puui.qpic.cn/media/test/cover/640'
        pic=BytesIO()
        Image.new('RGB',(640,360),'red').save(pic,'JPEG')
        return httpx.Response(200,headers={'content-type':'image/jpeg'},content=pic.getvalue())
    r=await links.obtain(page,transport=httpx.MockTransport(reply))
    assert calls==[page] and 'private' not in json.dumps(r)
    assert [c['source'] for c in r['images']]==['video_cover','cover']
    chosen=r['images'][0]
    assert chosen['width_hint']==640
    image=await links.obtain(page,image_id=chosen['id'],transport=httpx.MockTransport(reply))
    assert image['width']==640 and image['height']==360 and len(calls)==3
    with pytest.raises(links.LinkError,match='reference_image_changed'):
        await links.obtain(page,image_id=chosen['id'],transport=transport(video_article('wrong'),'text/html'))


@pytest.mark.parametrize('host,body',[
    ('news.qq.com.evil.org',video_article()),('news.qq.com',video_article('different')),
    ('news.qq.com',video_article(suffix=';console.log(1)')),
    ('news.qq.com',video_article(location='https://puui.qpic.cn.evil.org/test')),
    ('news.qq.com',video_article(location='https://user@puui.qpic.cn/test')),
    ('news.qq.com',video_article(location='https://puui.qpic.cn/test?private=yes'))])
async def test_article_metadata_never_executes_scripts_or_follows_unrelated_links(workspace,host,body):
    r=await links.obtain('https://'+host+'/rain/a/20260101A1234567',transport=transport(body,'text/html'))
    assert [v['source'] for v in r['images']]==['cover']


async def test_public_cover_repeated_in_body_keeps_first_caption_without_duplication(workspace):
    html=('<meta property="og:image" content="/a.jpg"><article>'
          '<p><img src="/a.jpg"></p><p>正文照片</p>'
          '<p><img src="/a.jpg"></p><p>其他页面线索</p></article>').encode()
    r=await links.obtain('https://example.org/page',transport=transport(html,'text/html'))
    entry,=r['images']
    assert entry['nearby_text']=='正文照片' and entry['context']=='body'
