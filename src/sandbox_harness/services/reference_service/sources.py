"""Search connectors with one upstream search per approved query. A returned citation never grants file access."""
import asyncio
import hashlib
import html
import logging
import json
import re
import time
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

import httpx
from pydantic import SecretStr
from sandbox_harness.common.catalog.reference_client import Lookup, STATION_SEARCH_TIMEOUT, WEB_SEARCH_TIMEOUT

from sandbox_harness.common.execution.request_admission import RequestAdmission
from sandbox_harness.common.security.network import normalize_host
from sandbox_harness.common.observability.observability import event
from . import douyin


STATION = {'bilibili': 'video', 'bilibili_opus': 'article'}
SITES = {'moegirl': 'zh.moegirl.org.cn', 'bwiki': 'wiki.biligame.com',
         'bilibili_web':'www.bilibili.com','bilibili_opus_web':'www.bilibili.com','douyin':'www.douyin.com',
         'xiaohongshu':'www.xiaohongshu.com'}
PUBLIC_PAGES = {
    'xiaohongshu':(r'/(?:explore|discovery/item)/[0-9a-fA-F]{24}','笔记页 /explore/ 或 /discovery/item/'),
    'bilibili_web':(r'/video/(?:BV[0-9A-Za-z]{10}|av[1-9][0-9]{0,18})','视频作品页 /video/'),
    'bilibili_opus_web':(r'/(?:read/cv|opus/)[1-9][0-9]{0,18}','图文正文 /read/cv 或 /opus/'),
    'douyin':(r'/video/[1-9][0-9]{0,18}','视频作品页 /video/'),
}
IMAGE_EXTENSIONS=('.jpg','.jpeg','.png','.webp')


class SourceFailure(Exception):
    def __init__(self,code,*,phase=None):
        self.phase=phase
        super().__init__(code)


def optional_items(row,key):
    value=row.get(key)
    if value is None:
        return ()
    if not isinstance(value,list):
        raise SourceFailure('reference_invalid_response')
    return value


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
        phase={'incomplete':'incomplete','failed':'upstream_failed'}.get(document.get('status'))
        raise SourceFailure('reference_invalid_response',phase=phase)
    for part in document['output']:
        if part.get('type')=='message':
            for block in part.get('content',[]):
                for ref in optional_items(block,'annotations'):
                    if ref.get('type')=='url_citation':
                        yield ref.get('url'),ref.get('title')
    # Search tools often emit all raw hits before the model supplies its citations.
    # Apply the result limit only after the final answer's references get a chance.
    for part in document['output']:
        if part.get('type')=='web_search_call':
            for ref in optional_items(part.get('action') or {},'sources'):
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
            if lookup.source in PUBLIC_PAGES:
                site=SITES[lookup.source]+('/video/' if lookup.source=='douyin' else '')
                count=douyin.pool_size(lookup.limit) if lookup.source=='douyin' else lookup.limit
                text=(f'site:{site} {text}。请检索公开的{PUBLIC_PAGES[lookup.source][1]}，'
                      f'引用至多{count}个可直接访问的作品页，附原始标题和完整链接。')
                if lookup.source in ('douyin','xiaohongshu'):
                    if lookup.source=='douyin':
                        text+='以首个主题短语为重点。检索时保留完整主题词，使用简短关键词。仅列标题和来源，不写介绍。'
                    text+=('仅使用网页检索工具的原始引用。优先标题与主题直接相关、可确认为单篇作品的条目。'
                           '排除搜索页、聚合页、用户页与无关推荐。找不到则留空，数量不足不补齐。')
            elif lookup.source in SITES:
                text='site:'+SITES[lookup.source]+' '+text
            elif lookup.source=='images':
                text=(f'检索公开图片：{text}。最多 {lookup.limit} 项，每项仅给简短标题和检索来源引用。'
                      '优先引用已核实的原图链接，没有直链则引用来源页。不要生成或推测图片地址。')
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

    async def lookup(self,lookup,*,allowed=lambda:True):
        try:
            return await self._perform(lookup,allowed)
        except SourceFailure as exc:
            phase=exc.phase or {
                'reference_invalid_response':'invalid_payload',
                'reference_source_not_connected':'not_connected',
                'reference_response_too_large':'oversize',
                'reference_source_limited':'limited',
                'reference_source_rejected':'rejected',
                'reference_source_unconfigured':'unconfigured',
            }.get(exc.args[0],'transport')
            event('reference.search.'+phase,level=logging.WARNING,
                  job_id=getattr(lookup,'job_id',''),provider='bilibili' if lookup.source in STATION else 'web')
            raise

    async def _perform(self,lookup,allowed):
        if not allowed():
            raise SourceFailure('reference_source_unconfigured')
        group='bilibili' if lookup.source in STATION else 'web'
        request=self.request(lookup)
        request.headers['Accept-Encoding']='identity'
        request.extensions['timeout']=httpx.Timeout(None,connect=5,write=5,pool=2).as_dict()
        # Use the fixed transport directly. Do not emit signed URLs in client logs.
        try:
            async with asyncio.timeout(WEB_SEARCH_TIMEOUT if group=='web' else STATION_SEARCH_TIMEOUT):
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
                                raise SourceFailure('reference_source_unavailable',
                                    phase='http_5xx' if 500<=response.status_code<600 else 'http_other')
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
            entries=candidates(lookup.source,json.loads(data))
            if lookup.source=='douyin':
                numbers={}
                for raw,_ in entries:
                    url=citation(raw)
                    number=douyin.work_id(url) if url else None
                    if number:
                        numbers[number]=None
                        if len(numbers)>=douyin.pool_size(lookup.limit):
                            break
                async with self.transport or httpx.AsyncHTTPTransport(retries=0,trust_env=False) as reader:
                    verified=await douyin.verify(lookup,list(numbers),reader,self.capacity,allowed)
                if verified is None:
                    raise SourceFailure('reference_invalid_response',phase='incomplete')
                return verified
            found={}
            pages={}
            note_ids=set()
            for raw,title in entries:
                url=citation(raw)
                if not url:
                    continue
                parsed=urlsplit(url)
                if lookup.source in SITES and parsed.hostname!=SITES[lookup.source]:
                    continue
                if lookup.source in PUBLIC_PAGES:
                    if not re.fullmatch(PUBLIC_PAGES[lookup.source][0]+'/?',parsed.path):
                        continue
                    url=url.removesuffix('/')
                if url in found or url in pages:
                    continue
                name=html.unescape(re.sub('<[^>]*>','',title[:500])) if isinstance(title,str) else ''
                result=dict(url=url,title=' '.join(name.split())[:160] or parsed.hostname)
                if lookup.source=='xiaohongshu':
                    note=url.rsplit('/',1)[-1].lower()
                    if note in note_ids:
                        continue
                    note_ids.add(note)
                    result['kind']='page'
                if lookup.source=='images':
                    if not parsed.path.lower().endswith(IMAGE_EXTENSIONS):
                        if len(pages)<lookup.limit:
                            pages[url]=dict(result,kind='page')
                        continue
                    result['kind']='image_link'
                found[url]=result
                if len(found)>=lookup.limit:
                    break
            return [*found.values(),*pages.values()][:lookup.limit]
        except (ValueError,AttributeError,TypeError,RecursionError):
            raise SourceFailure('reference_invalid_response') from None
        except (httpx.ConnectTimeout,httpx.ConnectError,httpx.PoolTimeout):
            raise SourceFailure('reference_source_not_connected') from None
        except (TimeoutError,httpx.TimeoutException):
            raise SourceFailure('reference_source_unavailable',phase='timeout') from None
        except (httpx.HTTPError,OSError):
            raise SourceFailure('reference_source_unavailable') from None
