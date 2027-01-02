"""Read one verified station part. Transient analysis previews never expose stream URLs."""
import asyncio
from collections import OrderedDict
import json
from pathlib import Path
import re
import socket
import sys
import tempfile
import time
from urllib.parse import urlsplit

import httpx

from sandbox_harness.common.catalog.reference_client import VideoDetails
from sandbox_harness.common.execution.request_admission import RequestAdmission
from sandbox_harness.common.security.network import public_address,normalize_host
from .sources import citation

LIMIT=24*1024**2
INPUT_LIMIT=96*1024**2


class VideoError(ValueError):
    pass


def public_cover(value):
    if not isinstance(value,str):
        return ''
    try:
        url=urlsplit(value)
        if url.scheme not in ('','http','https') or url.netloc not in {
                'i0.hdslb.com','i1.hdslb.com','i2.hdslb.com'}:
            return ''
        return citation(url._replace(scheme='https').geturl()) or ''
    except ValueError:
        return ''


async def read_to(request,limit,destination):
    request.extensions['timeout']=httpx.Timeout(15,connect=5,pool=2).as_dict()
    request.headers['accept-encoding']='identity'
    total=0
    async with httpx.AsyncHTTPTransport(retries=0,trust_env=False) as transport:
        response=await transport.handle_async_request(request)
        try:
            if response.status_code!=200:
                raise VideoError('video_source_rejected' if 400<=response.status_code<500 else 'video_unavailable')
            length=response.headers.get('content-length')
            if length and (not length.isdigit() or int(length)>limit):
                raise VideoError('video_size_limit')
            async for chunk in response.aiter_raw():
                total+=len(chunk)
                if total>limit:
                    raise VideoError('video_size_limit')
                destination(chunk)
            if not total or (length and int(length)!=total):
                raise VideoError('video_transfer_incomplete')
        finally:
            try:
                async with asyncio.timeout(.05):
                    await response.aclose()
            except (TimeoutError,httpx.HTTPError,OSError):
                pass


async def station_json(path,params,detail):
    target='http://pre-api.bilibili.co'+path
    headers={'Host':'pre-api.bilibili.com'} if detail else {}
    request=httpx.Request('GET',target,params=params,headers=headers)
    payload=bytearray()
    async with asyncio.timeout(12):
        await read_to(request,4*1024**2,payload.extend)
    value=json.loads(payload)
    if not isinstance(value,dict) or value.get('code')!=0 or not value.get('data'):
        raise VideoError('video_unavailable')
    return value['data']


async def locate(path,size,block,selection,fill):
    script=Path(__file__).with_name('clip_ranges.py').resolve()
    proc=await asyncio.create_subprocess_exec(sys.executable,'-I','-B',str(script),
        str(size),str(block),str(selection.start_ms),str(selection.end_ms),
        cwd=path.parent,env={'PATH':'/usr/bin:/bin'},stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,limit=128)
    try:
        while row:=await proc.stdout.readline():
            if not re.fullmatch(rb'[0-9]{1,6}\n',row):
                raise VideoError('video_range_invalid')
            await fill(int(row))
            proc.stdin.write(b'Y')
            await proc.stdin.drain()
        if await proc.wait():
            raise VideoError('video_preview_unavailable')
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def render(source,output,selection):
    args=['/usr/bin/ffmpeg','-nostdin','-v','error','-protocol_whitelist','file,pipe',
        '-threads','2','-ss',str(selection.start_ms/1000),'-f','mov','-i',str(source),
        '-t',str((selection.end_ms-selection.start_ms)/1000),'-an','-sn','-dn','-map','0:v:0',
        '-map_metadata','-1','-vf','scale=960:540:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1',
        '-c:v','libx264','-pix_fmt','yuv420p','-preset','veryfast','-threads','2',
        '-maxrate','1600k','-bufsize','3200k','-fs',str(LIMIT),'-movflags','+faststart',str(output)]
    process=await asyncio.create_subprocess_exec(*args,cwd=source.parent,env={'PATH':'/usr/bin:/bin'},
        stdin=asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
    try:
        async with asyncio.timeout(75):
            code=await process.wait()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if code or not output.exists() or not 0<output.stat().st_size<LIMIT:
        raise VideoError('video_preview_unavailable')
    probe=await asyncio.create_subprocess_exec('/usr/bin/ffprobe','-v','error','-protocol_whitelist','file,pipe',
        '-show_entries','format=duration','-of','csv=p=0',str(output),env={'PATH':'/usr/bin:/bin'},
        cwd=source.parent,stdin=asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL)
    try:
        async with asyncio.timeout(8):
            stdout,_=await probe.communicate()
    finally:
        if probe.returncode is None:
            probe.kill()
            await probe.wait()
    if probe.returncode or not abs(float(stdout)-(selection.end_ms-selection.start_ms)/1000)<.15:
        raise VideoError('video_duration_mismatch')
    return await asyncio.to_thread(output.read_bytes)


class VideoService:
    def __init__(self,concurrency):
        self.slots=RequestAdmission({'info':concurrency,'range':concurrency,'download':min(2,concurrency)},wait_milliseconds=0)
        self.cache=OrderedDict()

    async def info(self,query):
        async with self.slots.acquire('info'):
            aid=query.video.startswith('av')
            params={'aid':query.video[2:]} if aid else {'bvid':query.video}
            result=await station_json('/x/web-interface/view/detail',params,True)
            v=result['View']
            if (('av'+str(v['aid'])) if aid else v['bvid'])!=query.video:
                raise VideoError('video_identity_mismatch')
            parts=await station_json('/x/player/pagelist',{'bvid':v['bvid']},True)
            def select(rows):
                candidates=[row for row in rows if row['page']==query.page]
                if len(candidates)!=1:
                    raise VideoError('video_part_missing')
                return candidates[0]
            page=select(parts)
            detail=select(v['pages'])
            if detail['cid']!=page['cid']:
                raise VideoError('video_identity_mismatch')
            return VideoDetails(video=query.video,page=query.page,aid=v['aid'],bvid=v['bvid'],
                pages=len(parts),cid=page['cid'],seconds=page['duration'],part=(page.get('part') or detail.get('part') or '')[:300],
                title=v['title'][:300],author=v['owner']['name'][:128],cover=public_cover(v.get('pic')))

    async def download(self,url,path,bvid,selection,allowed):
        target=urlsplit(url)
        host=normalize_host(target.hostname or '')
        if (target.scheme not in {'http','https'} or not host.endswith(('.bilivideo.com','.bilivideo.cn'))
                or target.port is not None or target.username is not None or target.fragment or len(url)>8192):
            raise VideoError('video_origin_invalid')
        rows=await asyncio.get_running_loop().getaddrinfo(host,443 if target.scheme=='https' else 80,
                                                         type=socket.SOCK_STREAM)
        addresses={x[4][0] for x in rows}
        if not addresses or not all(public_address(addr) for addr in addresses):
            raise VideoError('video_origin_invalid')
        ip=sorted(addresses,key=lambda s:(':' in s,s))[0]
        pinned=target._replace(netloc='['+ip+']' if ':' in ip else ip).geturl()
        headers={'Host':host,'Referer':f'https://www.bilibili.com/video/{bvid}/',
                 'User-Agent':'Vela/1.0','Accept-Encoding':'identity'}
        block=512*1024
        with path.open('xb',buffering=0) as raw:
            async with httpx.AsyncHTTPTransport(retries=0,trust_env=False) as transport:
                size=None
                validator=None
                loaded=set()

                async def fill(index):
                    nonlocal size,validator
                    start=index*block
                    if (index in loaded or index<0 or (size is not None and start>=size)
                            or len(loaded)*block>=INPUT_LIMIT):
                        raise VideoError('video_size_limit')
                    if not allowed():
                        raise VideoError('reference_disabled')
                    end=start+block-1 if size is None else min(size-1,start+block-1)
                    req=httpx.Request('GET',pinned,headers={**headers,'Range':f'bytes={start}-{end}'},
                        extensions={'sni_hostname':host,'timeout':httpx.Timeout(15,connect=5).as_dict()})
                    response=None
                    try:
                        async with self.slots.acquire('range'):
                            response=await transport.handle_async_request(req)
                            if response.status_code not in (200,206):
                                raise VideoError('video_source_rejected' if 400<=response.status_code<500
                                                 else 'video_unavailable')
                            if response.headers.get('content-encoding','identity')!='identity':
                                raise VideoError('video_range_invalid')
                            tag=(response.headers.get('etag'),response.headers.get('last-modified'))
                            if validator is not None and validator!=tag:
                                raise VideoError('video_identity_mismatch')
                            validator=tag
                            if response.status_code==206:
                                result=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',response.headers.get('content-range',''))
                                if not result:
                                    raise VideoError('video_range_invalid')
                                low,high,total=map(int,result.groups())
                                if (total<=start or total>2**35 or low!=start or high!=min(end,total-1)
                                        or (size is not None and total!=size)):
                                    raise VideoError('video_range_invalid')
                                size=total
                                expected=high-low+1
                            else:
                                if index!=0:
                                    raise VideoError('video_range_invalid')
                                expected=int(response.headers.get('content-length','0'))
                                if not 0<expected<=INPUT_LIMIT:
                                    raise VideoError('video_size_limit')
                                size=expected
                            raw.seek(start)
                            received=0
                            async for part in response.aiter_raw():
                                received+=len(part)
                                if received>expected:
                                    raise VideoError('video_range_invalid')
                                raw.write(part)
                            if received!=expected:
                                raise VideoError('video_transfer_incomplete')
                            loaded.add(index)
                    finally:
                        if response is not None:
                            try:
                                async with asyncio.timeout(.05):
                                    await response.aclose()
                            except (TimeoutError,httpx.HTTPError,OSError):
                                pass

                await fill(0)
                if size==raw.tell():
                    return
                raw.truncate(size)
                await locate(path,size,block,selection,fill)

    async def clip(self,owner,thread,q,allowed):
        if not allowed():
            raise VideoError('reference_disabled')
        info=await self.info(q)
        if q.cid!=info.cid or q.end_ms>info.seconds*1000:
            raise VideoError('video_identity_mismatch')
        key=(owner,thread,info.aid,info.page,q.cid,q.start_ms,q.end_ms)
        now=time.monotonic()
        for k,(expiry,_) in list(self.cache.items()):
            if expiry<=now:
                del self.cache[k]
        if not allowed():
            raise VideoError('reference_disabled')
        if key in self.cache:
            return self.cache[key][1],True
        async with self.slots.acquire('download'):
            data=await station_json('/x/admin/tv/aigc/material',
                {'otype':1,'version':100,'cids':q.cid},False)
            media=data['aigc_material_map'][str(q.cid)]
            url=media.get('download_url') or media.get('dash_video_url')
            if not url:
                raise VideoError('video_unavailable')
            with tempfile.TemporaryDirectory() as tmp:
                raw=Path(tmp)/'source'
                async with asyncio.timeout(85):
                    await self.download(url,raw,info.bvid,q,allowed)
                if not allowed():
                    raise VideoError('reference_disabled')
                result=await render(raw,Path(tmp)/'preview.mp4',q)
            if not allowed():
                raise VideoError('reference_disabled')
            while self.cache and (len(self.cache)>=32 or sum(len(v[1]) for v in self.cache.values())+len(result)>64*1024**2):
                self.cache.popitem(last=False)
            self.cache[key]=(time.monotonic()+600,result)
            return result,False
