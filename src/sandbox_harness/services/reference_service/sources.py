"""Single-request search connectors. A returned citation never grants file access."""
import asyncio
import hashlib
import html
import json
import re
import time
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

import httpx
from pydantic import SecretStr
from sandbox_harness.common.catalog.reference_client import Lookup

from sandbox_harness.common.execution.request_admission import RequestAdmission
from sandbox_harness.common.security.network import normalize_host


STATION = {'bilibili': 'video', 'bilibili_opus': 'article'}
SITES = {'moegirl': 'zh.moegirl.org.cn', 'bwiki': 'wiki.biligame.com'}


class SourceFailure(Exception):
    pass


def citation(raw):
    if not isinstance(raw,str) or len(raw)>2048 or '\\' in raw or any(c.isspace() for c in raw):
        return None
    try:
        url=urlsplit(raw)
        if url.scheme!='https' or url.username is not None or url.port is not None:
            return None
        host=normalize_host(url.hostname or '')
        if '.' not in host or host.endswith(('.internal','.local','.localhost')) or not host.split('.')[-1].isalpha():
            return None
        return urlunsplit(('https',host,url.path,'',''))
    except ValueError:
        return None


def candidates(source, document):
    if source in STATION:
        if document.get('code',0)!=0 or not isinstance(document.get('result'),list):
            raise SourceFailure('reference_invalid_response')
        for hit in document['result']:
            if hit.get('type')!=STATION[source]:
                continue
            if source=='bilibili_opus':
                article=str(hit.get('id',''))
                if re.fullmatch('[1-9][0-9]{0,18}',article):
                    yield 'https://www.bilibili.com/read/cv'+article,hit.get('title')
                continue
            number=str(hit.get('aid',''))
            if hit.get('type')=='video' and re.fullmatch('[1-9][0-9]{0,18}',number):
                yield 'https://www.bilibili.com/video/av'+number,hit.get('title')
        return
    if document.get('status')!='completed' or not isinstance(document.get('output'),list):
        raise SourceFailure('reference_invalid_response')
    for part in document['output']:
        if part.get('type')=='message':
            for block in part.get('content',[]):
                for ref in block.get('annotations',[]):
                    if ref.get('type')=='url_citation':
                        yield ref.get('url'),ref.get('title')
        if part.get('type')=='web_search_call':
            for ref in part.get('action',{}).get('sources',[]):
                yield ref.get('url'),ref.get('title')


class SearchSources:
    def __init__(self, *, web_key='', bili_key='', bili_secret='', bili_source='', transport=None, concurrency=4):
        self.web_key=SecretStr(web_key)
        self.bili_key=SecretStr(bili_key)
        self.bili_secret=SecretStr(bili_secret)
        self.bili_source=bili_source
        self.transport=transport
        self.capacity=RequestAdmission({'web':concurrency,'bilibili':concurrency},wait_milliseconds=0)

    def request(self,lookup):
        if lookup.source not in STATION:
            if not self.web_key.get_secret_value():
                raise SourceFailure('reference_source_unconfigured')
            text=lookup.query
            if lookup.source in SITES:
                text='site:'+SITES[lookup.source]+' '+text
            elif lookup.source=='images':
                text='Search for public image sources and cite the original image URLs for: '+text
            return httpx.Request('POST','https://llmapi.bilibili.co/v1/responses',
                headers={'Authorization':'Bearer '+self.web_key.get_secret_value()},
                json={'input':text,'model':'deepseek-v4.1-flash',
                      'tools':[{'type':'deepseek_web_search'}],'max_output_tokens':4096})
        if not (self.bili_source and self.bili_key.get_secret_value() and self.bili_secret.get_secret_value()):
            raise SourceFailure('reference_source_unconfigured')
        fields={'keyword':lookup.query,'page':1,'pagesize':lookup.limit,'search_type':STATION[lookup.source],
                'from_source':self.bili_source,'appkey':self.bili_key.get_secret_value(),
                'ts':int(time.time()),'userid':0,'build':36407000,'use_area':0,
                'main_ver':'v3','device':'android','mobi_app':'android','platform':'android'}
        query=urlencode(sorted(fields.items()),quote_via=quote)
        signature=hashlib.md5(usedforsecurity=False)
        signature.update(query.encode())
        signature.update(self.bili_secret.get_secret_value().encode())
        origin='http://updream-overseas.internal.bilibili.co'
        return httpx.Request('GET',origin+'/main/search?'+query+'&sign='+signature.hexdigest())

    async def lookup(self,lookup):
        group='bilibili' if lookup.source in STATION else 'web'
        request=self.request(lookup)
        request.headers['Accept-Encoding']='identity'
        # Use the fixed transport directly. Do not emit signed URLs in client logs.
        try:
            async with asyncio.timeout(30 if group=='web' else 6):
                async with self.transport or httpx.AsyncHTTPTransport(retries=0,trust_env=False) as transport:
                    response=None
                    try:
                        async with self.capacity.acquire(group):
                            response=await transport.handle_async_request(request)
                            if response.status_code==429:
                                raise SourceFailure('reference_source_limited')
                            if 400<=response.status_code<500 and response.status_code!=408:
                                raise SourceFailure('reference_source_rejected')
                            if response.status_code!=200:
                                raise SourceFailure('reference_source_unavailable')
                            data=bytearray()
                            async for block in response.aiter_bytes():
                                if len(data)+len(block)>2*1024*1024:
                                    raise SourceFailure('reference_response_too_large')
                                data.extend(block)
                    finally:
                        if response is not None:
                            # Admission has ended. Never hold the RPC open on a slow failed stream.
                            try:
                                async with asyncio.timeout(.05):
                                    await response.aclose()
                            except (TimeoutError,httpx.HTTPError,OSError):
                                pass
            found={}
            for raw,title in candidates(lookup.source,json.loads(data)):
                url=citation(raw)
                if not url or url in found:
                    continue
                parsed=urlsplit(url)
                if lookup.source in SITES and parsed.hostname!=SITES[lookup.source]:
                    continue
                if lookup.source=='images' and not parsed.path.lower().endswith(('.jpg','.jpeg','.png','.webp')):
                    continue
                name=html.unescape(re.sub('<[^>]*>','',title[:500])) if isinstance(title,str) else ''
                found[url]=dict(url=url,title=' '.join(name.split())[:160] or urlsplit(url).hostname)
                if len(found)>=lookup.limit:
                    break
            return list(found.values())
        except (ValueError,AttributeError,TypeError,RecursionError):
            raise SourceFailure('reference_invalid_response') from None
        except (httpx.ConnectTimeout,httpx.ConnectError,httpx.PoolTimeout):
            raise SourceFailure('reference_source_not_connected') from None
        except (TimeoutError,httpx.HTTPError,OSError):
            raise SourceFailure('reference_source_unavailable') from None
