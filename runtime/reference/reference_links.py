"""Read one authorized public link through the signed Sandbox proxy."""
import argparse
import asyncio
import hashlib
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urljoin,urlsplit,urlunsplit
import uuid
import zlib

import httpx
from sandbox_runtime.tool_io import reference_failure
from .reference_posts import Post,approved
from .reference_images import PageImages
from PIL import Image


WORKSPACE=Path('/workspace')
MAX_BYTES=128*1024*1024
MAX_PAGE=512*1024
MAX_PIXELS=16_777_216
# Only file containers, never nested playlists, external manifests, plugins or network inputs.
FORMATS='mov,matroska,webm,mp3,wav,flac,ogg,aac,avi,mpegts'
INPUT_OPTIONS=['-v','error','-protocol_whitelist','file','-format_whitelist',FORMATS,'-threads','1']
PLATFORMS={'douyin.com':'douyin','iesdouyin.com':'douyin','xiaohongshu.com':'xiaohongshu',
           'rednote.com':'xiaohongshu','xhslink.com':'xiaohongshu','xhslink.cn':'xiaohongshu','bilibili.com':'bilibili','b23.tv':'bilibili'}
IDENTITIES={'douyin':r'/(?:share/)?(?:video|note)/([1-9][0-9]{0,18})/?',
            'xiaohongshu':r'/(?:[a-z]{2}/)?(?:explore|discovery/item)/([0-9a-fA-F]{24})/?',
            'bilibili':r'/(?:video|opus|read)/((?:av|cv)?[1-9][0-9]{0,18}|BV[0-9a-zA-Z]{10})/?'}


class LinkError(ValueError):
    pass


def require(condition,code):
    if not condition:
        raise LinkError(code)


def share_text(value):
    require(0<len(value)<=4096,'reference_input_invalid')
    links=re.findall(r'https?://[^\s<>"“”]+',value,re.I)
    require(len(links)==1,'reference_input_invalid')
    raw=links[0].rstrip('。，、！；）】')
    if raw!=value:
        require(platform_of(input_url(raw)) in ('douyin','xiaohongshu','bilibili'),'reference_input_invalid')
    return raw


def input_url(raw):
    # Only the platform's own shared short URLs support an initial scheme upgrade.
    if re.match(r'^http://(?:xhslink\.(?:com|cn)|v\.douyin\.com)/',raw,re.I):
        raw='https://'+raw[7:]
    return public_url(raw)


def public_url(raw):
    require(isinstance(raw,str) and 0<len(raw)<=4096 and not re.search(r'[\\\s\x00-\x1f\x7f]',raw),
            'reference_link_invalid')
    try:
        value=urlsplit(raw)
        hostname=(value.hostname or '').encode('idna').decode('ascii').lower()
        port=value.port
    except ValueError:
        raise LinkError('reference_link_invalid') from None
    labels=hostname.split('.')
    require(value.scheme=='https' and value.username is None and port in (None,443)
            and len(hostname)<=253 and len(labels)>1 and re.fullmatch('[a-z]{2,63}',labels[-1])
            and all(re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',p) for p in labels)
            and not set(labels)&{'localhost','internal','local','lan','intranet','onion','invalid','home'}
            and not hostname.endswith('.bilibili.co'),'reference_link_invalid')
    return urlunsplit(('https',hostname,value.path or '/',value.query,''))


def proxy_url():
    # Explicit proxy, no NO_PROXY or environment fallback. The Gateway validates every DNS answer.
    proxy=os.environ.get('HTTPS_PROXY','')
    target=urlsplit(proxy)
    gateway=urlsplit(os.environ.get('HARNESS_GATEWAY_URL',''))
    require(target.scheme=='http' and target.username and target.password=='turn'
            and target.hostname and target.port and target.hostname==gateway.hostname
            and not target.query and not target.fragment and target.path in ('','/'),
            'reference_proxy_unavailable')
    return proxy


class Title(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_title=False
        self.parts=[]

    def handle_starttag(self,tag,attrs):
        if tag=='title':
            self.in_title=True

    def handle_endtag(self,tag):
        if tag=='title':
            self.in_title=False

    def handle_data(self,data):
        if self.in_title:
            self.parts.append(data)


def platform_of(url):
    host=urlsplit(url).hostname
    return next((v for domain,v in PLATFORMS.items() if host==domain or host.endswith('.'+domain)),'web')


def identity(url):
    platform=platform_of(url)
    match=re.fullmatch(IDENTITIES[platform],urlsplit(url).path) if platform in IDENTITIES else None
    return (platform,match[1]) if match else None


def page_metadata(url,data,meta,selection):
    parser=Title()
    parser.feed(data.decode('utf-8',errors='replace'))
    title=' '.join(''.join(parser.parts).split())
    result=dict(meta,kind='page',media_verified=False)
    match=re.fullmatch(IDENTITIES[meta['platform']],urlsplit(url).path) if meta['platform'] in IDENTITIES else None
    if match:
        result['resource_id']=match[1]
    if (title and title.isprintable() and not re.search(
            r'([?=<>]|://|token|cookie|password|secret|bearer|[A-Za-z0-9_-]{36,})',title,re.I)):
        result['title']=title[:160]
    if meta['platform']=='web':
        parser=PageImages(url,public_url)
        parser.feed(data.decode('utf-8',errors='replace'))
        candidates=parser.candidates()
        if candidates:
            result['images']=candidates
        if selection and selection.get('image_id'):
            ident=selection['image_id']
            if any(v['id']==ident for v in candidates):
                selection['location']=parser.choices[ident][0]
    if match and meta['platform'] in ('douyin','xiaohongshu'):
        post=Post(meta['platform'],match[1])
        post.feed(data.decode('utf-8',errors='replace'))
        result.update(post.describe())
        if selection and 'kind' in selection:
            selection['location']=post.selected(selection['kind'],selection['item'])
    return result


async def gzip_page(response,target,cap):
    # Some public HTML responses ignore Accept-Encoding. Limit both wire bytes
    # and decompressed bytes before buffering, even for a single deflate block.
    decoder=zlib.decompressobj(16+zlib.MAX_WBITS)
    received=0
    try:
        async for chunk in response.aiter_raw(chunk_size=32768):
            received+=len(chunk)
            require(received<=cap,'reference_input_too_large')
            target.write(decoder.decompress(chunk,cap-target.tell()))
            if decoder.eof or target.tell()==cap:
                return target.tell()
    except zlib.error:
        raise LinkError('reference_encoding_unavailable') from None
    raise LinkError('reference_download_incomplete')


def share_request(url,platform,original):
    parsed=urlsplit(url)
    require(platform_of(url)==platform,'reference_redirect_invalid')
    section=re.sub(r'^/[a-z]{2}/','/',parsed.path).split('/')[1]
    if section in ('login','passport'):
        raise LinkError('reference_login_required')
    if section in ('error','404'):
        raise LinkError('reference_post_unavailable')
    work=identity(url)
    if original and work and work!=original:
        raise LinkError('reference_post_changed')
    if platform=='douyin' and work and parsed.hostname in ('www.douyin.com','douyin.com','m.douyin.com'):
        # Select the public mobile representation from the work ID alone.
        kind='note' if '/note/' in parsed.path else 'video'
        url=f'https://www.iesdouyin.com/share/{kind}/{work[1]}/'
    return url,original or work


async def fetch(url,target,client,*,selection=None,cdn=None,image_only=False):
    url=public_url(url)
    original=identity(url)
    platform=platform_of(url)
    social=not cdn and platform in ('douyin','xiaohongshu')
    visited=set()
    async with asyncio.timeout(60):
        for redirects in range(4):
            headers={'Accept-Encoding':'identity','User-Agent':'Vela/1.0'}
            if image_only:
                require(platform_of(url)=='web','reference_image_invalid')
            if cdn:
                require(approved(cdn,url),'reference_media_origin_denied')
            elif social:
                url,original=share_request(url,platform,original)
                headers.update({'User-Agent':'Vela/1.0 (Mobile)','Sec-CH-UA-Mobile':'?1',
                                'Accept':'text/html,application/xhtml+xml'})
            elif original and identity(url) and identity(url)!=original:
                raise LinkError('reference_post_changed')
            require(url not in visited,'reference_redirect_invalid')
            visited.add(url)
            request=httpx.Request('GET',url,headers=headers)
            request.extensions['timeout']=httpx.Timeout(15,connect=5).as_dict()
            response=await client.handle_async_request(request)
            try:
                if response.status_code in (301,302,303,307,308):
                    location=response.headers.get('location')
                    require(redirects<3 and location,'reference_redirect_invalid')
                    url=public_url(urljoin(url,location))
                    continue
                if cdn and response.status_code==410:
                    raise LinkError('reference_media_expired')
                if response.status_code in (401,403,407,412,429,451):
                    raise LinkError('reference_link_denied')
                require(response.status_code==200,'reference_link_unavailable')
                encoding=response.headers.get('content-encoding','identity').lower()
                mime=response.headers.get('content-type','').split(';',1)[0].strip().lower()
                web=mime in ('text/html','application/xhtml+xml')
                if image_only:
                    require(mime.startswith('image/') or mime=='application/octet-stream','reference_image_invalid')
                require(not (web and cdn),'reference_media_unavailable')
                require(not (selection and not web),'reference_post_unavailable')
                require(encoding=='identity' or (web and encoding=='gzip'),'reference_encoding_unavailable')
                require(web or mime.startswith(('image/','video/','audio/')) or mime=='application/octet-stream',
                        'reference_format_unsupported')
                cap=(2*1024**2 if social else MAX_PAGE) if web else MAX_BYTES
                declared=response.headers.get('content-length')
                if declared is not None and not web:
                    require(declared.isdecimal() and 0<int(declared)<=cap,'reference_input_too_large')
                length=0
                if encoding=='gzip':
                    length=await gzip_page(response,target,cap)
                else:
                    async for chunk in response.aiter_bytes(chunk_size=128*1024):
                        if web:
                            chunk=chunk[:cap-length]
                        length+=len(chunk)
                        require(length<=cap,'reference_input_too_large')
                        target.write(chunk)
                        if web and length==cap:
                            break
                require(length and (web or declared is None or length==int(declared)),'reference_download_incomplete')
                host=urlsplit(url).hostname
                platform=platform_of(url)
                result=dict(host=host,platform=platform,redirects=redirects)
                if web:
                    target.seek(0)
                    return page_metadata(url,target.read(cap),result,selection)
                return result
            finally:
                await response.aclose()


def allocate(role,suffix):
    filename='public-reference-'+uuid.uuid4().hex+suffix
    result=subprocess.run([sys.executable,'-m','sandbox_runtime.file_cli','allocate',
        '--role',role,'--name',filename],capture_output=True,timeout=12,check=True)
    path=Path(json.loads(result.stdout)['path'])
    root=WORKSPACE/('tmp' if role=='temporary' else 'project/work')
    require(path.is_absolute() and path.name==filename and path.resolve()==path and path.is_relative_to(root),
            'reference_storage_invalid')
    return path


def command(args,timeout=20):
    return subprocess.run(args,check=True,timeout=timeout,stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env={'PATH':os.environ['PATH']}).stdout


def inspect(path):
    with path.open('rb') as raw:
        signature=raw.read(12)
    if signature.startswith((b'\x89PNG',b'\xff\xd8',b'GIF8')) or signature[8:12]==b'WEBP':
        with Image.open(path,formats=['JPEG','PNG','WEBP','GIF']) as picture:
            require(0<picture.width*picture.height<=MAX_PIXELS,'reference_dimensions_invalid')
            picture.load()
            return dict(kind='image',width=picture.width,height=picture.height),'.'+picture.format.lower()
    raw=command(['ffprobe',*INPUT_OPTIONS,'-show_entries',
        'format=format_name,duration:stream=codec_type,width,height:stream_disposition=attached_pic',
        '-of','json',str(path)])
    info=json.loads(raw)
    streams=info['streams']
    duration=float(info['format']['duration'])
    require(math.isfinite(duration) and duration>0,'reference_duration_invalid')
    video=next((v for v in streams if v.get('codec_type')=='video' and
                not v.get('disposition',{}).get('attached_pic')),None)
    audio=any(a.get('codec_type')=='audio' for a in streams)
    require(video or audio,'reference_format_unsupported')
    container=info['format']['format_name'].split(',')[0]
    suffix={'mov':'.mp4' if video else '.m4a','matroska':'.mkv','mpegts':'.ts'}.get(container,'.'+container)
    result=dict(kind='audio',duration_seconds=duration,has_audio=audio)
    if video:
        require(0<video['width']*video['height']<=MAX_PIXELS,'reference_dimensions_invalid')
        result.update(kind='video',width=video['width'],height=video['height'])
    command(['ffmpeg','-nostdin',*INPUT_OPTIONS,'-xerror','-i',str(path),'-map','0:V:0' if video else '0:a:0',
             '-t','0.15','-f','null','-'])
    return result,suffix


def crop(path,target,media,start,end):
    require(media['kind']!='image' and end<=media['duration_seconds']+.001,'reference_window_invalid')
    options=(['-map','0:V:0','-map','0:a:0?','-vf','scale=trunc(iw/2)*2:trunc(ih/2)*2',
              '-c:v','libx264','-preset','veryfast','-pix_fmt','yuv420p','-threads','1']
             if media['kind']=='video' else ['-map','0:a:0'])
    command(['ffmpeg','-nostdin',*INPUT_OPTIONS,'-xerror','-ss',str(start),'-i',str(path),
       '-t',str(end-start),*options,'-map_metadata','-1','-map_chapters','-1','-c:a','aac',
       '-fs',str(MAX_BYTES),'-f','mp4',str(target)],timeout=90)


def cached(path,sha256):
    require(path.is_absolute() and path.is_relative_to(WORKSPACE/'project/work') and path.resolve()==path
            and re.fullmatch('[0-9a-f]{64}',sha256 or ''),'reference_cache_invalid')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as source:
        info=os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and 0<info.st_size<=MAX_BYTES,
                'reference_cache_invalid')
        require(hashlib.file_digest(source,'sha256').hexdigest()==sha256,'reference_cache_changed')


def publish(source,suffix):
    destination=allocate('editable',suffix)
    with tempfile.NamedTemporaryFile(dir=destination.parent,delete=False) as temp:
        staged=Path(temp.name)
        try:
            with source.open('rb') as raw:
                shutil.copyfileobj(raw,temp,length=256*1024)
            temp.flush()
            require(0<temp.tell()<=MAX_BYTES,'reference_input_too_large')
            os.link(staged,destination)
        finally:
            staged.unlink(missing_ok=True)
    return destination


async def page_image(url,target,client,image_id):
    require(platform_of(url)=='web','reference_image_invalid')
    choice={'image_id':image_id}
    page=await fetch(url,target,client,selection=choice)
    require(page['platform']=='web' and choice.get('location'),'reference_image_changed')
    target.seek(0)
    target.truncate()
    result=await fetch(choice['location'],target,client,image_only=True)
    return dict(**result,selected_image=image_id,source_host=page['host'])


async def post_media(url,target,client,kind,item):
    platform=platform_of(url)
    require(platform in ('douyin','xiaohongshu'),'reference_post_unavailable')
    original=None
    previous=None
    for attempt in range(2):
        selection=dict(kind=kind,item=item)
        target.seek(0)
        target.truncate()
        page=await fetch(url,target,client,selection=selection)
        key=page.get('resource_id')
        require(page['platform']==platform and key,'reference_post_unavailable')
        require(not original or original==key,'reference_post_changed')
        original=key
        location=selection.get('location')
        require(location,'reference_media_unavailable')
        require(location!=previous,'reference_media_expired')
        previous=location
        target.seek(0)
        target.truncate()
        try:
            await fetch(location,target,client,cdn=platform)
        except LinkError as exc:
            if not attempt and exc.args==('reference_media_expired',):
                continue
            raise
        return dict(platform=platform,resource_id=key,selection=kind,item=item,refreshed=bool(attempt),
                    redirects=page['redirects'],title=page.get('title',''),author=page.get('author',''))


async def obtain(url=None,*,reuse=None,sha256=None,start=None,end=None,transport=None,media=None,item=1,image_id=None):
    window=start is not None or end is not None
    require(not window or (start is not None and end is not None and math.isfinite(start)
            and math.isfinite(end) and 0<=start<end and end-start<=300),'reference_window_invalid')
    require(bool(url)!=bool(reuse) and bool(reuse)==bool(sha256),'reference_input_invalid')
    require((media is None or (url and media in ('image','cover','video'))) and
            (item==1 or (media=='image' and 1<=item<=32)),'reference_input_invalid')
    if image_id is not None:
        require(url and not media and not window and re.fullmatch('[0-9a-f]{64}',image_id),
                'reference_input_invalid')
    requested='image' if image_id else media
    cleanup=[]
    try:
        if url:
            url=input_url(url)
            if transport is None:
                transport=httpx.AsyncHTTPTransport(proxy=proxy_url(),trust_env=False,retries=0)
        if reuse:
            source=Path(reuse)
            cached(source,sha256)
            meta=dict(reused=True)
        else:
            source=allocate('temporary','.bin')
            with source.open('x+b') as target:
                cleanup.append(source)
                async with transport as client:
                    if image_id:
                        meta=await page_image(url,target,client,image_id)
                    elif requested:
                        meta=await post_media(url,target,client,requested,item)
                    else:
                        meta=await fetch(url,target,client)
            if meta.get('kind')=='page':
                return meta
            meta['reused']=False
        media,suffix=inspect(source)
        if requested:
            require(media['kind']==('video' if requested=='video' else 'image'),'reference_media_kind_mismatch')
        if window:
            target=allocate('temporary','.mp4')
            require(not target.exists() and not target.is_symlink(),'reference_storage_invalid')
            cleanup.append(target)
            crop(source,target,media,start,end)
            if reuse:
                cached(source,sha256)
            media,suffix=inspect(target)
            require(abs(media['duration_seconds']-(end-start))<=.15,'reference_window_incomplete')
            source=target
            meta.update(start=start,end=end)
        if window or not reuse:
            source=publish(source,suffix)
        with source.open('rb') as raw:
            info=os.fstat(raw.fileno())
            digest=hashlib.file_digest(raw,'sha256').hexdigest()
        if reuse and not window:
            require(digest==sha256,'reference_cache_changed')
        return dict(**meta,**media,path=str(source),media_verified=True,size=info.st_size,sha256=digest)
    except LinkError:
        raise
    except httpx.ProxyError:
        raise LinkError('reference_link_denied') from None
    except (TimeoutError,httpx.TimeoutException):
        raise LinkError('reference_link_timeout') from None
    except (OSError,ValueError,TypeError,KeyError,httpx.HTTPError,
            Image.DecompressionBombError,subprocess.SubprocessError):
        raise LinkError('reference_media_unavailable') from None
    finally:
        for path in cleanup:
            path.unlink(missing_ok=True)


class Parser(argparse.ArgumentParser):
    def error(self,message):
        raise LinkError('reference_input_invalid')


def main(argv=None):
    parser=Parser()
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--url')
    group.add_argument('--stdin',action='store_true')
    group.add_argument('--reuse',type=Path)
    parser.add_argument('--media',choices=['video','cover','image'])
    parser.add_argument('--item',type=int,default=1)
    parser.add_argument('--image-id')
    parser.add_argument('--sha256')
    parser.add_argument('--start',type=float)
    parser.add_argument('--end',type=float)
    try:
        args=parser.parse_args(argv)
        url=share_text(sys.stdin.read(4098).strip()) if args.stdin else args.url
        value=asyncio.run(obtain(url,reuse=args.reuse,sha256=args.sha256,start=args.start,end=args.end,media=args.media,item=args.item,image_id=args.image_id))
    except Exception as exc:
        code=exc.args[0] if isinstance(exc,LinkError) and exc.args else 'reference_media_unavailable'
        print(json.dumps(reference_failure("reference-links", code), ensure_ascii=False))
        return 1
    print(json.dumps(value,ensure_ascii=False))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
