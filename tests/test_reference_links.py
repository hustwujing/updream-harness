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
    assert page==dict(kind='page',media_verified=False,platform='douyin',host='www.douyin.com',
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
