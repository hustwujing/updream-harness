"""Private catalog API. Readiness is independent of liveness and external providers."""
import asyncio
from contextlib import asynccontextmanager
import hashlib
import hmac
import os
import stat
import struct
from pathlib import Path

import asyncpg
import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse, Response
from pydantic import Field, SecretStr, ValidationError
import uvicorn

from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
from sandbox_harness.common.security.internal_task_signing import verify_internal_task_request
from sandbox_harness.common.catalog.reference_client import DISCOVERY_SERVICE_TIMEOUT, ReferenceQuery, ReferenceSelection, MemberSelection, PREVIEW, PATH, RESOLVE, EXPORT, ExportRequest, DISCOVER, ResearchRequest
from sandbox_harness.common.security.internal_task_nonce import InternalTaskNonceCache, InternalTaskNonceUnavailable
from sandbox_harness.common.storage.objects import ObjectStore
from .repository import Catalog
from .details import extract_member
from .sources import SearchSources,SourceFailure
from .video import VideoService,VideoError
from sandbox_harness.common.catalog.reference_client import VIDEO_INFO,VIDEO_CLIP,VideoQuery,ClipRequest


class ServiceSettings(ReferenceSwitch):
    reference_source_concurrency: int = Field(4,ge=1,le=64,description="每进程每个外部检索来源的最大并发请求数。")
    reference_web_key: SecretStr | None = Field(None,description="授权的联网检索模型身份。")
    reference_bili_key: SecretStr | None = Field(None,description="B 站检索应用标识。")
    reference_bili_secret: SecretStr | None = Field(None,description="B 站检索签名密钥。")
    reference_bili_source: str = Field("",repr=False,description="B 站检索来源标识。")
    reference_database_url: SecretStr | None = Field(None, description="Reference 专用只读数据库账号。")
    reference_api_key: SecretStr | None = Field(None, description="仅 API 到 Reference 的内部签名身份。")
    reference_gateway_key: SecretStr | None = Field(None, description="仅 Gateway 到 Reference 的内部签名身份。")


    reference_worker_key: SecretStr | None = Field(None, description="Job Worker 原件读取签名身份。")
    reference_object_root: Path | None = Field(None, description="当前服务专用的素材对象目录。")
    reference_nonce_redis_url: SecretStr | None = Field(None, description="Vela 内部签名防重放缓存地址。")


def credential_readable(fd,info):
    """Allow private files or systemd's root + single service UID read-only ACL."""
    uid=os.geteuid()
    if info.st_uid not in (0,uid):
        return False
    if not info.st_mode&0o077:
        return True
    if info.st_uid or not uid or stat.S_IMODE(info.st_mode)!=0o440:
        return False
    # Linux POSIX ACL v2. The group bits represent the ACL mask, not group access.
    # Allow exactly user::r--, user:<service>:r--, group::---, mask::r--, other::---.
    unset=0xffffffff
    entries=((1,4,unset),(2,4,uid),(4,0,unset),(16,4,unset),(32,0,unset))
    expected=struct.pack('<I',2)+b''.join(struct.pack('<HHI',*e) for e in entries)
    try:
        return os.getxattr(fd,'system.posix_acl_access')==expected
    except (OSError,AttributeError):
        return False


def service_settings():
    """Resolve only credentials explicitly mounted for this service."""
    settings=ServiceSettings()
    configured=os.environ.get('CREDENTIALS_DIRECTORY')
    if not configured or not settings.reference_enabled or not settings.search_sources():
        return settings
    root=Path(configured)
    values={}
    try:
        if not root.is_absolute() or root.resolve(strict=True)!=root or not root.is_dir():
            raise ValueError
        for name in ('reference_web_key','reference_bili_key','reference_bili_secret','reference_bili_source'):
            source='web' if name=='reference_web_key' else 'bilibili'
            if source not in settings.search_sources():
                continue
            path=root/('SANDBOX_HARNESS_'+name.upper())
            try:
                fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            except FileNotFoundError:
                continue
            with os.fdopen(fd,'rb') as stream:
                info=os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or not credential_readable(fd,info)
                        or info.st_nlink!=1 or info.st_size>8192):
                    raise ValueError
                value=stream.read(8193).decode('utf-8').removesuffix('\n')
            if not value or not value.isprintable() or value.strip()!=value:
                raise ValueError
            values[name]=value
        return ServiceSettings(**values)
    except (OSError,ValueError,RuntimeError):
        raise ValueError('reference_credential_invalid') from None


class VideoInfoRequest(VideoQuery):
    owner_id: str = Field(min_length=1,max_length=160)
    thread_id: str = Field(min_length=1,max_length=160)


class Search(ReferenceQuery):
    owner_id: str = Field(min_length=1,max_length=160)
    thread_id: str = Field(min_length=1,max_length=160)


class Resolve(ReferenceSelection):
    owner_id: str = Field(min_length=1,max_length=160)
    thread_id: str = Field(min_length=1,max_length=160)


class Preview(MemberSelection):
    owner_id: str = Field(min_length=1,max_length=160)
    thread_id: str = Field(min_length=1,max_length=160)


def error(code,status):
    return JSONResponse({'code':code},status_code=status,headers={'Cache-Control':'no-store'})


def member_chunks(objects,digest,member):
    if member.get('original_ref'):
        yield from objects.iter_bytes(member['original_ref'],maximum=member['size'],chunk_size=256*1024)
        return
    with extract_member(objects,digest,member['id'],maximum=member['size']) as source:
        while chunk:=source.read(256*1024):
            yield chunk


async def stream_object(objects,digest,member,request,repo,switch):
    # Reading and verifying an entire compressed object must not block the HTTP loop.
    from starlette.concurrency import iterate_in_threadpool
    chunks=member_chunks(objects,digest,member)
    try:
        async for chunk in iterate_in_threadpool(chunks):
            if not switch.visible(request.owner_id):
                raise RuntimeError('reference_disabled')
            if not await repo.export_active(request.snapshot_id,request.item_id,request.version):
                raise RuntimeError('reference_export_revoked')
            yield chunk
    finally:
        await asyncio.to_thread(chunks.close)


def create_app(switch, catalog=None, keys=None, *, nonces=None):
    clients={name:{'appkey':value} for name,value in (keys or {}).items()
             if name in ('api','gateway','job-worker') and len(value)>=32}
    if len({row['appkey'] for row in clients.values()})!=len(clients):
        raise ValueError('reference_identity_conflict')

    @asynccontextmanager
    async def lifespan(app):
        app.state.catalog=catalog
        app.state.nonces=nonces
        app.state.objects=None
        app.state.sources=None
        if switch.reference_enabled and switch.search_sources() and 'job-worker' in clients:
            def credential(field):
                return field.get_secret_value() if field else ''
            app.state.sources=SearchSources(web_key=credential(switch.reference_web_key),
                bili_key=credential(switch.reference_bili_key),bili_secret=credential(switch.reference_bili_secret),
                bili_source=switch.reference_bili_source,concurrency=switch.reference_source_concurrency)
        if switch.reference_enabled and (clients.keys() & {'api','job-worker'}) and getattr(switch,'reference_object_root',None):
            root=switch.reference_object_root
            if not root.is_absolute() or root.resolve()!=root or not root.is_dir() or root.stat().st_mode & 0o077:
                raise ValueError('reference_storage_invalid')
            app.state.objects=ObjectStore(root)
        pool=None
        if catalog is None and switch.reference_enabled and clients and switch.reference_database_url:
            dsn=switch.reference_database_url.get_secret_value().replace('postgresql+asyncpg://','postgresql://')
            if not dsn.startswith('postgresql://'):
                raise ValueError('reference_database_invalid')
            pool=await asyncpg.create_pool(dsn,min_size=0,max_size=2,command_timeout=2)
            app.state.catalog=Catalog(pool)
        try:
            if nonces is None and switch.reference_enabled and clients and switch.reference_nonce_redis_url:
                app.state.nonces=InternalTaskNonceCache(
                    switch.reference_nonce_redis_url.get_secret_value(), "vela:reference:")
            yield
        finally:
            if app.state.nonces is not None and nonces is None:
                await app.state.nonces.close()
            if pool:
                await pool.close()

    app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)

    @app.get('/health')
    async def health():
        return {'status':'ok','enabled':switch.enabled()}

    @app.get('/ready')
    async def ready():
        if not switch.enabled():
            return error('reference_disabled',503)
        try:
            async with asyncio.timeout(2):
                if clients and app.state.nonces and app.state.catalog and await app.state.catalog.ready():
                    await app.state.nonces.initialize()
                    return {'status':'ready'}
        except (asyncpg.PostgresError,OSError,TimeoutError,InternalTaskNonceUnavailable):
            pass
        return error('reference_catalog_unavailable',503)

    video=VideoService(getattr(switch,'reference_source_concurrency',1))

    @app.post(VIDEO_INFO)
    @app.post(VIDEO_CLIP)
    @app.post(PREVIEW)
    @app.post(DISCOVER)
    @app.post(EXPORT)
    @app.post(RESOLVE)
    @app.post(PATH)
    async def search(request:Request):
        if not switch.permits('new'):
            return error('reference_disabled',503)
        repo=app.state.catalog
        if repo is None or app.state.nonces is None:
            return error('reference_catalog_unavailable',503)
        if request.headers.get('appid') not in clients:
            return error('reference_unauthorized',401)
        if request.scope['query_string'] or request.headers.get('content-type')!='application/json':
            return error('reference_invalid_request',400)
        try:
            deadlines={DISCOVER:DISCOVERY_SERVICE_TIMEOUT,VIDEO_INFO:26,VIDEO_CLIP:210}
            async with asyncio.timeout(deadlines.get(request.url.path,2)):
                body=bytearray()
                async for part in request.stream():
                    if len(body)+len(part)>16384:
                        return error('reference_request_too_large',413)
                    body.extend(part)
                actual=hashlib.sha256(body).hexdigest().encode()
                if not hmac.compare_digest(actual,request.headers.get('content-sha256','').encode()):
                    return error('reference_unauthorized',401)
                try:
                    caller,_=await verify_internal_task_request(app.state.nonces,clients,request)
                except ValueError:
                    return error('reference_unauthorized',401)
                action=request.url.path
                if (action in (DISCOVER,EXPORT,VIDEO_CLIP))!=(caller=='job-worker'):
                    return error('reference_scope_denied',403)
                if action==PREVIEW and caller!='api':
                    return error('reference_scope_denied',403)
                if action==VIDEO_INFO and caller!='gateway':
                    return error('reference_scope_denied',403)
                values={VIDEO_INFO:VideoInfoRequest,VIDEO_CLIP:ClipRequest,PREVIEW:Preview,DISCOVER:ResearchRequest,EXPORT:ExportRequest, RESOLVE:Resolve, PATH:Search}[action].model_validate_json(body)
                if not switch.visible(values.owner_id):
                    return error('reference_disabled',503)
                if action in (VIDEO_INFO,VIDEO_CLIP):
                    def allowed():
                        return switch.visible(values.owner_id) and 'bilibili' in switch.search_sources()
                    if not allowed():
                        return error('reference_disabled',503)
                    try:
                        if action==VIDEO_INFO:
                            info=await video.info(values)
                            if not allowed():
                                return error('reference_disabled',503)
                            return JSONResponse(info.model_dump(),headers={'Cache-Control':'no-store'})
                        data,hit=await video.clip(values.owner_id,values.thread_id,values,allowed)
                        return Response(data,media_type='video/mp4',headers={'Cache-Control':'no-store',
                            'X-Material-Format':'mp4','X-Material-Id':values.member_id,
                            'X-Preview-Cache':'hit' if hit else 'miss'})
                    except VideoError as exc:
                        status={'video_source_rejected':403,'video_identity_mismatch':409,
                                'video_part_missing':409,'video_size_limit':413,
                                'video_unavailable':502,'reference_disabled':503}.get(exc.args[0],422)
                        response = error(exc.args[0], status)
                        if exc.args[0] == 'video_part_missing':
                            response.headers['X-Reference-Outcome'] = 'part_missing'
                        return response
                    except (httpx.HTTPError,TypeError,KeyError,AttributeError,ValueError,TimeoutError,OSError):
                        return error('video_unavailable',502)
                if isinstance(values,Preview):
                    if app.state.objects is None:
                        return error('reference_storage_unavailable',503)
                    params=values.model_dump(exclude={'owner_id','thread_id'})
                    ref=await repo.preview_ref(**params)
                    data=await asyncio.to_thread(app.state.objects.get,ref,maximum=256*1024)
                    if not switch.visible(values.owner_id) or await repo.preview_ref(**params)!=ref:
                        return error('reference_disabled',503)
                    return Response(data,media_type='image/jpeg',headers={'Cache-Control':'no-store'})
                if isinstance(values,ResearchRequest):
                    if values.source not in switch.search_sources():
                        return error('reference_disabled',503)
                    if app.state.sources is None:
                        return error('reference_disabled',503)
                    try:
                        found=await app.state.sources.lookup(values,allowed=lambda:(
                            switch.visible(values.owner_id) and values.source in switch.search_sources()))
                    except SourceFailure as exc:
                        status={'reference_source_not_connected':424,
                                'reference_source_rejected':422,
                                'reference_source_unconfigured':424,
                                'reference_source_limited':429}.get(exc.args[0],502)
                        rejected=error(exc.args[0],status)
                        if exc.phase in ('incomplete','upstream_failed'):
                            rejected.headers['X-Reference-Outcome']=exc.phase
                        return rejected
                    if not switch.visible(values.owner_id):
                        return error('reference_disabled',503)
                    return JSONResponse({'sources':found},headers={'Cache-Control':'no-store'})
                if isinstance(values,ExportRequest):
                    if app.state.objects is None:
                        return error('reference_storage_unavailable',503)
                    digest,member=await repo.export_source(**values.model_dump(
                        exclude={'owner_id','thread_id','job_id','generation'}))
                    if not switch.visible(values.owner_id):
                        return error('reference_disabled',503)
                    return StreamingResponse(stream_object(app.state.objects,digest,member,values,repo,switch),
                        media_type='application/octet-stream',headers={
                            'Content-Length':str(member['size']),'Cache-Control':'no-store',
                            'X-Material-Format':member['format'],'X-Material-Id':member['id']})
                if isinstance(values,Resolve):
                    result=await repo.resolve(**values.model_dump(exclude={'owner_id','thread_id'}))
                else:
                    result=await repo.search(**values.model_dump())
                if not switch.enabled():
                    return error('reference_disabled',503)
                return JSONResponse(result,headers={'Cache-Control':'no-store'})
        except ValidationError:
            return error('reference_invalid_request',422)
        except ValueError as exc:
            if exc.args==('reference_cursor_stale',):
                return error('reference_cursor_stale',409)
            return error('reference_catalog_unavailable',503)
        except (asyncpg.PostgresError,OSError,TimeoutError,InternalTaskNonceUnavailable):
            return error('reference_catalog_unavailable',503)
    return app


def run():
    settings=service_settings()
    keys={name:key.get_secret_value() for name,key in
          [('gateway',settings.reference_gateway_key),('api',settings.reference_api_key),
           ('job-worker',settings.reference_worker_key)] if key}
    uvicorn.run(create_app(settings,keys=keys),host='127.0.0.1',port=settings.reference_port,
                access_log=False,proxy_headers=False,limit_concurrency=32)


if __name__=='__main__':
    run()
