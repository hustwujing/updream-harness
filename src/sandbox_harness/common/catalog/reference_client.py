"""Scoped, signed loopback client for read-only shared material metadata."""
import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
import os
import secrets
import time
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch,STATION_SOURCES,WEB_SOURCES
from sandbox_harness.common.security.internal_task_signing import sign_internal_task_request

# Fit the entire RPC inside the reference.discover Job.
STATION_SEARCH_TIMEOUT=6
WEB_SEARCH_TIMEOUT=120
DISCOVERY_SERVICE_TIMEOUT=130
DISCOVERY_RPC_TIMEOUT=140

PATH='/internal/v1/catalog/search'
RESOLVE='/internal/v1/catalog/resolve'
DISCOVER='/internal/v1/research/discover'
PREVIEW='/internal/v1/catalog/preview'
EXPORT='/internal/v1/materials/export'
Kind=Literal['character','blueprint','squad','style','preset','subtitle','sound']


class ReferenceUnavailable(Exception):
    pass


VIDEO_INFO='/internal/v1/video/info'
VIDEO_CLIP='/internal/v1/video/clip'


class VideoQuery(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    video: str=Field(pattern=r'^(av[1-9][0-9]{0,17}|BV[0-9A-Za-z]{10})$')
    page: int=Field(default=1,ge=1,le=10000)


class VideoDetails(VideoQuery):
    aid: int=Field(gt=0,lt=2**63)
    bvid: str=Field(pattern=r'^BV[0-9A-Za-z]{10}$')
    cid: int=Field(gt=0,lt=2**63)
    pages: int=Field(gt=0)
    seconds: int=Field(gt=0)
    title: str=Field(max_length=300)
    author: str=Field(max_length=128)
    part: str=Field(max_length=300)
    cover: str=Field(max_length=2048)


class ClipSelection(VideoQuery):
    cid: int=Field(gt=0,lt=2**63)
    start_ms: int=Field(ge=0,lt=2**40)
    end_ms: int=Field(gt=0,lt=2**40)

    @model_validator(mode='after')
    def window(self):
        if not 100<=self.end_ms-self.start_ms<=90000:
            raise ValueError('video_invalid_window')
        return self

    @property
    def member_id(self):
        return hashlib.sha256(json.dumps(self.model_dump(include=set(ClipSelection.model_fields)),
            sort_keys=True,separators=(',',':')).encode()).hexdigest()


class ClipRequest(ClipSelection):
    owner_id: str=Field(min_length=1,max_length=160)
    thread_id: str=Field(min_length=1,max_length=160)
    job_id: str=Field(pattern=r'^[a-f0-9]{32}$')
    generation: int=Field(ge=1)


class ReferenceQuery(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    query: str = Field(max_length=200)
    types: list[Kind] = Field(default_factory=lambda:['character','blueprint','squad','style','preset','subtitle','sound'],min_length=1,max_length=7)
    limit: int = Field(5,ge=1,le=20)
    cursor: str | None = Field(None,max_length=128)


class ReferenceSelection(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    snapshot_id: str = Field(pattern=r'^[a-f0-9]{64}$')
    item_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    version: int = Field(ge=1,lt=2**63)


class Lookup(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,str_strip_whitespace=True)
    source: Literal[*WEB_SOURCES,*STATION_SOURCES]
    query: str=Field(min_length=1,max_length=200)
    limit: int=Field(default=5,ge=1,le=20)


class ResearchQuery(Lookup):
    request_id: str=Field(pattern=r'^[a-f0-9]{32}$')


class ResearchRequest(ResearchQuery):
    owner_id: str=Field(min_length=1,max_length=160)
    thread_id: str=Field(min_length=1,max_length=160)
    job_id: str=Field(pattern=r'^[a-f0-9]{32}$')
    generation: int=Field(ge=1)


class Citation(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    kind: Literal['image_link','page'] | None = None
    title: str=Field(max_length=256)
    url: str=Field(max_length=2048,pattern=r'^https://')


class ResearchResult(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    sources: list[Citation]=Field(max_length=20)


class MemberSelection(ReferenceSelection):
    member_id: str = Field(pattern=r'^[a-f0-9]{64}$')


class ExportRequest(MemberSelection):
    owner_id: str = Field(min_length=1,max_length=160)
    thread_id: str = Field(min_length=1,max_length=160)
    job_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    generation: int = Field(ge=1)


class Shot(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id: str
    title: str
    duration_ms: int | None
    slots: list[str]
    media_id: str | None


class Variant(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id: str
    title: str
    duration_ms: int | None
    segments: int
    shots: list[Shot]


class Slot(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    slot_id: str
    role_name: str
    layer_kind: str


class Member(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id: str = Field(pattern=r'^[a-f0-9]{64}$')
    preview: bool = False
    label: str = ""
    format: str
    size: int


class MaterialDetail(ReferenceSelection):
    title: str
    kind: Kind
    slots: list[Slot]
    variants: list[Variant]
    media: list[Member]
    media_count: int
    traits: list[str] = Field(default_factory=list)
    appearances: list[str]
    aspect: str
    sound: str


class CatalogRow(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    kind: Kind
    item_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    version: int = Field(ge=1)
    title: str = Field(min_length=1,max_length=512)
    score: int = Field(ge=0)
    missing_members: int = Field(ge=0)


class CatalogPage(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    snapshot_id: str = Field(pattern=r'^[a-f0-9]{64}$')
    items: list[CatalogRow] = Field(max_length=20)
    next_cursor: str | None = Field(None,max_length=128)


class ReferenceClient:
    def __init__(self,switch,caller,key,*,transport=None):
        if caller not in ('api','gateway','job-worker'):
            raise ValueError('reference_caller_invalid')
        self.switch=switch
        self.caller=caller
        self.key=SecretStr(key)
        self.transport=transport

    @classmethod
    def configured(cls,caller):
        switch=ReferenceSwitch()
        key=os.getenv(f"SANDBOX_HARNESS_REFERENCE_{('worker' if caller=='job-worker' else caller).upper()}_KEY",'') if switch.reference_enabled else ''
        return cls(switch,caller,key)

    def admit(self, owner_id, *, account_owner):
        return len(self.key.get_secret_value()) >= 32 and self.switch.admit(owner_id, account_owner=account_owner, browser_owner=owner_id)

    def visible(self, owner_id, *, restricted=False):
        return len(self.key.get_secret_value())>=32 and self.switch.visible(owner_id, restricted=restricted)

    async def search(self,owner_id,thread_id,query):
        return await self._read(owner_id,thread_id,query,PATH,CatalogPage)

    async def resolve(self,owner_id,thread_id,query):
        result=await self._read(owner_id,thread_id,query,RESOLVE,MaterialDetail)
        if any(result[k]!=v for k,v in query.model_dump().items()):
            raise ReferenceUnavailable('reference_invalid_receipt')
        return result

    def _signed(self,owner_id,thread_id,query,path):
        if not self.visible(owner_id):
            raise ReferenceUnavailable('reference_disabled')
        body=json.dumps({**query.model_dump(),"owner_id":owner_id,"thread_id":thread_id},
                        ensure_ascii=False,separators=(',',':')).encode()
        stamp=str(int(time.time()))
        nonce=secrets.token_hex(16)
        digest=hashlib.sha256(body).hexdigest()
        signature=sign_internal_task_request(self.key.get_secret_value(),appid=self.caller,
            timestamp=stamp,nonce=nonce,method='POST',path=path.encode(),query=b'',
            content_type='application/json',body_sha256=digest)
        headers={'appid':self.caller,'timestamp':stamp,'nonce':nonce,'sign':signature,
                 'content-type':'application/json','content-sha256':digest,'accept-encoding':'identity'}
        url=f'http://127.0.0.1:{self.switch.reference_port}{path}'
        return url,headers,body

    async def video(self,owner,thread,query):
        if self.caller!='gateway' or 'bilibili' not in self.switch.search_sources():
            raise ReferenceUnavailable('reference_scope_denied')
        result=await self._read(owner,thread,query,VIDEO_INFO,VideoDetails,timeout=28)
        if result['video']!=query.video or result['page']!=query.page:
            raise ReferenceUnavailable('reference_invalid_receipt')
        return result

    @asynccontextmanager
    async def export(self,request:ExportRequest|ClipRequest,maximum:int):
        if self.caller!='job-worker':
            raise ReferenceUnavailable('reference_scope_denied')
        clip=isinstance(request,ClipRequest)
        if clip and 'bilibili' not in self.switch.search_sources():
            raise ReferenceUnavailable('reference_scope_denied')
        url,headers,body=self._signed(request.owner_id,request.thread_id,request,VIDEO_CLIP if clip else EXPORT)
        try:
            async with asyncio.timeout(225 if clip else 120), httpx.AsyncClient(transport=self.transport,trust_env=False,
                    timeout=220 if clip else 30,follow_redirects=False) as client:
                async with client.stream('POST',url,headers=headers,content=body) as response:
                    if clip:
                        problem={403:'video_source_rejected',409:'video_selection_changed',
                                 413:'video_preview_too_large',422:'video_preview_invalid'}.get(response.status_code)
                        if problem:
                            raise ReferenceUnavailable(problem)
                    elif response.status_code == 409:
                        raise ReferenceUnavailable('reference_cursor_stale')
                    elif response.status_code in (401, 403):
                        raise ReferenceUnavailable('reference_scope_denied')
                    response.raise_for_status()
                    if clip and response.headers.get('x-material-format')!='mp4':
                        raise ReferenceUnavailable('reference_invalid_receipt')
                    try:
                        member=Member(id=response.headers['x-material-id'],format=response.headers['x-material-format'],
                                      size=int(response.headers['content-length']))
                    except (KeyError, ValueError):
                        raise ReferenceUnavailable('reference_invalid_receipt') from None
                    if (member.id!=request.member_id or not 0<member.size<=maximum
                            or not member.format.isalnum() or len(member.format)>8):
                        raise ReferenceUnavailable('reference_invalid_receipt')

                    async def content():
                        remaining=member.size
                        async for chunk in response.aiter_bytes():
                            if not self.visible(request.owner_id):
                                raise ReferenceUnavailable('reference_disabled')
                            remaining-=len(chunk)
                            if remaining<0:
                                raise ReferenceUnavailable('reference_invalid_receipt')
                            yield chunk
                        if remaining or not self.visible(request.owner_id):
                            raise ReferenceUnavailable('reference_invalid_receipt')
                    yield member,content()
        except (TimeoutError,httpx.HTTPError,KeyError):
            raise ReferenceUnavailable('reference_export_unavailable') from None

    async def preview(self,owner,thread,selection):
        if self.caller!='api':
            raise ReferenceUnavailable('reference_scope_denied')
        return await self._read(owner,thread,selection,PREVIEW,None)

    async def research(self,request:ResearchRequest):
        if self.caller!='job-worker' or request.source not in self.switch.search_sources():
            raise ReferenceUnavailable('reference_scope_denied')
        result=await self._read(request.owner_id,request.thread_id,request,DISCOVER,ResearchResult,timeout=DISCOVERY_RPC_TIMEOUT)
        if request.source=='images' and any(not x.get('kind') for x in result['sources']):
            raise ReferenceUnavailable('reference_invalid_receipt')
        return result['sources']

    async def _read(self,owner_id,thread_id,query,path,model,*,timeout=2):
        url,headers,body=self._signed(owner_id,thread_id,query,path)
        try:
            async with asyncio.timeout(timeout), httpx.AsyncClient(transport=self.transport,trust_env=False,timeout=timeout,
                                                             follow_redirects=False) as client:
                async with client.stream('POST',url,headers=headers,content=body) as response:
                    if path==DISCOVER:
                        if response.status_code == 502:
                            cause = {'incomplete':'reference_result_incomplete',
                                     'upstream_failed':'reference_source_failed'}.get(
                                         response.headers.get('X-Reference-Outcome'))
                            if cause:
                                raise ReferenceUnavailable(cause)
                        rejected={401:'reference_source_rejected',403:'reference_source_rejected',
                                  422:'reference_source_rejected',424:'reference_source_not_connected',
                                  429:'reference_source_limited'}.get(response.status_code)
                        if rejected:
                            raise ReferenceUnavailable(rejected)
                    if path == VIDEO_INFO and response.status_code != 200:
                        if response.status_code == 409 and response.headers.get("X-Reference-Outcome") == "part_missing":
                            raise ReferenceUnavailable("reference_video_part_missing")
                        problem = {403: "reference_video_rejected", 409: "reference_video_changed",
                                   422: "reference_video_invalid"}.get(response.status_code, "reference_video_unavailable")
                        raise ReferenceUnavailable(problem)
                    if response.status_code==409:
                        raise ReferenceUnavailable('reference_cursor_stale')
                    response.raise_for_status()
                    data=bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data)+len(chunk)>(262144 if path in (RESOLVE,PREVIEW) else 65536):
                            raise ReferenceUnavailable('reference_invalid_receipt')
                        data.extend(chunk)
                if path==PREVIEW:
                    if not self.visible(owner_id) or not data.startswith(b'\xff\xd8\xff'):
                        raise ReferenceUnavailable('reference_invalid_receipt')
                    return bytes(data)
                result=model.model_validate_json(data)
        except (httpx.ConnectTimeout,httpx.ConnectError,httpx.PoolTimeout):
            raise ReferenceUnavailable('reference_source_not_connected') from None
        except (TimeoutError,httpx.HTTPError,ValueError):
            raise ReferenceUnavailable('reference_catalog_unavailable') from None
        if not self.visible(owner_id):
            raise ReferenceUnavailable('reference_disabled')
        return result.model_dump(exclude_none=True) if model is ResearchResult else result.model_dump()
