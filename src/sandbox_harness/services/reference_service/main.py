"""Private catalog API. Readiness is independent of liveness and external providers."""
import asyncio
from contextlib import asynccontextmanager
import hashlib
import hmac

import asyncpg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import Field, SecretStr, ValidationError
import uvicorn

from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
from sandbox_harness.common.security.internal_task_signing import verify_internal_task_request
from sandbox_harness.common.catalog.reference_client import ReferenceQuery, PATH
from sandbox_harness.common.security.internal_task_nonce import InternalTaskNonceCache, InternalTaskNonceUnavailable
from .repository import Catalog


class ServiceSettings(ReferenceSwitch):
    reference_database_url: SecretStr | None = Field(None, description="Reference 专用只读数据库账号。")
    reference_api_key: SecretStr | None = Field(None, description="仅 API 到 Reference 的内部签名身份。")
    reference_gateway_key: SecretStr | None = Field(None, description="仅 Gateway 到 Reference 的内部签名身份。")


    reference_nonce_redis_url: SecretStr | None = Field(None, description="Vela 内部签名防重放缓存地址。")


class Search(ReferenceQuery):
    owner_id: str = Field(min_length=1,max_length=160)
    thread_id: str = Field(min_length=1,max_length=160)


def error(code,status):
    return JSONResponse({'code':code},status_code=status,headers={'Cache-Control':'no-store'})


def create_app(switch, catalog=None, keys=None, *, nonces=None):
    clients={name:{'appkey':value} for name,value in (keys or {}).items()
             if name in ('api','gateway') and len(value)>=32}
    if len({row['appkey'] for row in clients.values()})!=len(clients):
        raise ValueError('reference_identity_conflict')

    @asynccontextmanager
    async def lifespan(app):
        app.state.catalog=catalog
        app.state.nonces=nonces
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
            async with asyncio.timeout(2):
                body=bytearray()
                async for part in request.stream():
                    if len(body)+len(part)>16384:
                        return error('reference_request_too_large',413)
                    body.extend(part)
                actual=hashlib.sha256(body).hexdigest().encode()
                if not hmac.compare_digest(actual,request.headers.get('content-sha256','').encode()):
                    return error('reference_unauthorized',401)
                try:
                    await verify_internal_task_request(app.state.nonces,clients,request)
                except ValueError:
                    return error('reference_unauthorized',401)
                values=Search.model_validate_json(body)
                if not switch.visible(values.owner_id):
                    return error('reference_disabled',503)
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
    settings=ServiceSettings()
    keys={name:key.get_secret_value() for name,key in
          [('gateway',settings.reference_gateway_key),('api',settings.reference_api_key)] if key}
    uvicorn.run(create_app(settings,keys=keys),host='127.0.0.1',port=settings.reference_port,
                access_log=False,proxy_headers=False,limit_concurrency=32)


if __name__=='__main__':
    run()
