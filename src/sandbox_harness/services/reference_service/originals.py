"""Verify and materialize digest-pinned public originals for approved character deliveries."""
import hashlib
import io
import re
import time
from zipfile import ZipFile

import av
import httpx
from PIL import Image

from .details import label,media_id
from .packages import InvalidPackage,parse,require


MAX_BYTES=32*1024**2
MAX_PIXELS=16_777_216
IMAGE=re.compile(r'https://i[0-9]\.hdslb\.com/bfs/(?:[A-Za-z0-9_-]+/)+[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)')
VOICE=re.compile(r'https://boss-shjd\.biliapi\.net/updream/aniforge/skill-assets/(?:[A-Za-z0-9_-]+/)+[A-Za-z0-9_-]+\.wav')


def references(path):
    with ZipFile(path) as package:
        meta=parse(package.read('files/manifest.json'))
        names=set(package.namelist())
    for variant in [meta,*(meta.get('style_variants') or [])]:
        if not isinstance(variant,dict):
            continue
        for field,pattern in [('views',IMAGE),('preloaded_audio',VOICE)]:
            for row in variant.get(field) or []:
                if not isinstance(row,dict) or not row.get('cloud_asset_id'):
                    continue
                local=row.get('path')
                if local and 'files/'+local in names:
                    continue
                url=row['cloud_asset_id']
                digest=row.get('sha256')
                require(isinstance(url,str) and len(url)<=2048 and pattern.fullmatch(url),
                        'reference_origin_invalid')
                require(isinstance(digest,str) and re.fullmatch('[0-9a-f]{64}',digest),
                        'reference_original_invalid')
                voice=field=='preloaded_audio'
                title=' · '.join(filter(None,[label(variant.get('label')),
                      '声音' if voice else '',label(row.get('audio_type') if voice else row.get('role_tag'))]))
                yield url,digest,voice,title[:100],row


def fetch(url):
    # Fixed HTTPS origins only. Never use the Operator's cookies, proxy or API credentials.
    deadline=time.monotonic()+45
    request=httpx.Request('GET',url,headers={'Accept-Encoding':'identity'},
                          extensions={'timeout':httpx.Timeout(12,connect=5).as_dict()})
    try:
        with httpx.HTTPTransport(trust_env=False,retries=0) as transport:
            response=transport.handle_request(request)
            try:
                require(response.status_code==200,'reference_original_unavailable')
                length=response.headers.get('content-length')
                require(not length or (length.isdecimal() and int(length)<=MAX_BYTES),'reference_original_size')
                body=bytearray()
                for chunk in response.iter_raw():
                    require(time.monotonic()<deadline,'reference_original_timeout')
                    require(len(body)+len(chunk)<=MAX_BYTES,'reference_original_size')
                    body.extend(chunk)
                require(body and (not length or len(body)==int(length)),'reference_original_size')
                return bytes(body)
            finally:
                response.close()
    except (httpx.HTTPError,OSError,TimeoutError):
        raise InvalidPackage('reference_original_unavailable') from None


def validate(raw,voice,row):
    try:
        if voice:
            with av.open(io.BytesIO(raw),format='wav',options={'protocol_whitelist':'pipe'}) as container:
                require(len(container.streams)==1 and len(container.streams.audio)==1,'reference_original_invalid')
                track=container.streams.audio[0]
                rate=track.rate
                require(0<rate<=192000 and 1<=track.channels<=8 and
                        rate==row.get('sample_rate_hz',rate) and track.channels==row.get('channels',track.channels),
                        'reference_original_invalid')
                samples=0
                for frame in container.decode(track):
                    samples+=frame.samples
                    require(samples<=rate*300,'reference_original_invalid')
                expected=row.get('duration_sec',samples/rate)
                require(samples>0 and abs(samples/rate-expected)<.15,'reference_original_invalid')
            return 'wav'
        with Image.open(io.BytesIO(raw),formats=['PNG','JPEG','WEBP']) as img:
            require(img.width*img.height<=MAX_PIXELS and img.width==row.get('width',img.width)
                    and img.height==row.get('height',img.height),'reference_original_invalid')
            img.load()
            return img.format.lower()
    except InvalidPackage:
        raise
    except (OSError,ValueError,TypeError,Image.DecompressionBombError,av.error.FFmpegError):
        raise InvalidPackage('reference_original_invalid') from None


def materialize(objects,items,pending,permit,thumbnail):
    cached=count=0
    for index,entries in pending:
        item=items[index]
        details=item['details']
        for url,digest,voice,title,row in entries:
            require(permit(),'reference_disabled')
            ref='sha256:'+digest
            try:
                objects.size(ref,maximum=MAX_BYTES)
                raw=objects.get(ref,maximum=MAX_BYTES)
                cached+=1
            except FileNotFoundError:
                raw=fetch(url)
                require(hashlib.sha256(raw).hexdigest()==digest,'reference_digest_mismatch')
            except (ValueError,OSError):
                raise InvalidPackage('reference_storage_corrupt') from None
            fmt=validate(raw,voice,row)
            require(permit(),'reference_disabled')
            require(objects.put(raw)[0]==ref,'reference_storage_corrupt')
            key=media_id(item['sha256'],'original:'+digest)
            mapping=details.setdefault('originals',{})
            if key in mapping:
                continue
            require(len(details['media'])<100,'reference_archive_limit')
            member=dict(id=key,format=fmt,size=len(raw),label=title)
            if not voice and len(item['previews'])<12:
                thumbnail(objects,raw,member,item['previews'])
            mapping[key]=ref
            details['media'].append(member)
            details['media_count']+=1
            count+=1
    return dict(cloud_members=count,cloud_cached=cached)
