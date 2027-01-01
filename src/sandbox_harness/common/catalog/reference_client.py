"""Scoped, signed loopback client for read-only shared material metadata."""
import asyncio
import hashlib
import json
import os
import secrets
import time
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
from sandbox_harness.common.security.internal_task_signing import sign_internal_task_request

PATH='/internal/v1/catalog/search'
Kind=Literal['character','blueprint','squad']


class ReferenceUnavailable(Exception):
    pass


class ReferenceQuery(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    query: str = Field(max_length=200)
    types: list[Kind] = Field(default_factory=lambda:['character','blueprint','squad'],min_length=1,max_length=3)
    limit: int = Field(5,ge=1,le=20)
    cursor: str | None = Field(None,max_length=128)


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
        if caller not in ('api','gateway'):
            raise ValueError('reference_caller_invalid')
        self.switch=switch
        self.caller=caller
        self.key=SecretStr(key)
        self.transport=transport

    @classmethod
    def configured(cls,caller):
        switch=ReferenceSwitch()
        key=os.getenv(f'SANDBOX_HARNESS_REFERENCE_{caller.upper()}_KEY','') if switch.reference_enabled else ''
        return cls(switch,caller,key)

    def visible(self,owner_id):
        return len(self.key.get_secret_value())>=32 and self.switch.visible(owner_id)

    async def search(self,owner_id,thread_id,query):
        if not self.visible(owner_id):
            raise ReferenceUnavailable('reference_disabled')
        body=json.dumps(dict(**query.model_dump(),owner_id=owner_id,thread_id=thread_id),
                        ensure_ascii=False,separators=(',',':')).encode()
        stamp=str(int(time.time()))
        nonce=secrets.token_hex(16)
        digest=hashlib.sha256(body).hexdigest()
        signature=sign_internal_task_request(self.key.get_secret_value(),appid=self.caller,
            timestamp=stamp,nonce=nonce,method='POST',path=PATH.encode(),query=b'',
            content_type='application/json',body_sha256=digest)
        headers={'appid':self.caller,'timestamp':stamp,'nonce':nonce,'sign':signature,
                 'content-type':'application/json','content-sha256':digest,'accept-encoding':'identity'}
        url=f'http://127.0.0.1:{self.switch.reference_port}{PATH}'
        try:
            async with asyncio.timeout(2), httpx.AsyncClient(transport=self.transport,trust_env=False,
                                                             follow_redirects=False) as client:
                async with client.stream('POST',url,headers=headers,content=body) as response:
                    if response.status_code==409:
                        raise ReferenceUnavailable('reference_cursor_stale')
                    response.raise_for_status()
                    data=bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data)+len(chunk)>65536:
                            raise ReferenceUnavailable('reference_invalid_receipt')
                        data.extend(chunk)
                result=CatalogPage.model_validate_json(data)
        except (TimeoutError,httpx.HTTPError,ValueError):
            raise ReferenceUnavailable('reference_catalog_unavailable') from None
        if not self.visible(owner_id):
            raise ReferenceUnavailable('reference_disabled')
        return result.model_dump()
