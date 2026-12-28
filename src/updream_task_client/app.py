from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote_from_bytes, unquote_to_bytes, urlencode

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response,StreamingResponse,JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sandbox_harness.common.execution.request_admission import (
    RequestAdmission,RequestAdmissionMiddleware,process_share)


VISITOR_COOKIE="updream_b_uid"


class ClientSettings(BaseSettings):
    model_config=SettingsConfigDict(env_prefix="SANDBOX_HARNESS_",env_file=None,
                                    extra="ignore",hide_input_in_errors=True)
    task_client_bind_host:str="127.0.0.1"
    task_client_bind_port:int=Field(default=24768,ge=1024,le=65535)
    task_client_ali_base_url:str="http://127.0.0.1:24767"
    task_client_ali_base_urls:list[str]=Field(default_factory=list,
        description="可用 API 实例 URL 列表；仅在连接尚未建立时按顺序故障转移。")
    task_client_appid:str=Field(min_length=1,max_length=64)
    task_client_appkey:str=Field(min_length=32,repr=False)
    task_client_default_extern_user_id:str=Field(default="internal-task-demo",min_length=1,max_length=160)
    task_client_cookie_signing_key:str=Field(default="",repr=False,
        description="匿名浏览器 Cookie 的 HMAC 密钥；为空时使用 appkey 的域隔离派生值。")
    task_client_cookie_ttl_seconds:int=Field(default=365*86400,ge=3600,le=10*365*86400,
        description="匿名浏览器身份 Cookie 的有效秒数。")
    task_client_upstream_global_concurrency:int=Field(default=256,ge=1,le=8192,
        description="全部 TaskClient 实例合计允许同时代理的普通上游请求数。")
    task_client_control_global_concurrency:int=Field(default=64,ge=1,le=2048,
        description="全部 TaskClient 实例合计为取消、暂停、恢复和确认保留的代理并发数。")
    task_client_upload_global_concurrency:int=Field(default=4,ge=1,le=256,
        description="全部 TaskClient 实例合计允许同时转发的上传数。")
    task_client_spool_memory_bytes:int=Field(default=1024*1024,ge=64*1024,le=64*1024*1024,
        description="请求体在内存中暂存的最大字节数，超过后自动落到 DATA_ROOT/tmp。")
    data_root:Path=Path(".data")
    service_instance_count:int=Field(default=1,ge=1,le=64)
    service_instance_index:int=Field(default=0,ge=0,le=63)
    request_admission_wait_milliseconds:int=Field(default=50,ge=0,le=5000)
    request_admission_retry_after_seconds:int=Field(default=1,ge=1,le=60)


def canonical_query(raw: bytes) -> bytes:
    if not raw:return b""
    rows=[]
    for field in raw.decode("ascii").split("&"):
        key,separator,value=field.partition("=")
        encode=lambda item:quote_from_bytes(unquote_to_bytes(item),safe="-_.~")
        rows.append((encode(key),encode(value if separator else "")))
    return "&".join(f"{key}={value}" for key,value in sorted(rows)).encode()


def signed_headers(settings:ClientSettings,method:str,path:str,query:bytes,body:bytes,content_type:str,
                   *,body_sha256:str|None=None):
    timestamp=str(int(time.time()));nonce=uuid.uuid4().hex
    digest=body_sha256 or hashlib.sha256(body).hexdigest()
    signing=b"\n".join((b"UPDREAM-TASK-V1",settings.task_client_appid.encode(),
        timestamp.encode(),nonce.encode(),method.upper().encode(),path.encode(),
        canonical_query(query),content_type.encode(),digest.encode()))
    signature=hmac.new(settings.task_client_appkey.encode(),signing,hashlib.sha256).hexdigest()
    return {"appid":settings.task_client_appid,"timestamp":timestamp,"nonce":nonce,
        "content-sha256":digest,"sign":signature,
        **({"content-type":content_type} if content_type else {})}


def cookie_key(settings:ClientSettings)->bytes:
    source=(settings.task_client_cookie_signing_key or settings.task_client_appkey).encode()
    return hmac.new(source,b"updream-task-client-cookie-v1",hashlib.sha256).digest()


def resolve_visitor(raw:str|None,settings:ClientSettings)->tuple[str,str|None]:
    key=cookie_key(settings)
    if raw:
        version,separator,remainder=raw.partition(".")
        visitor,separator2,signature=remainder.partition(".")
        expected=hmac.new(key,(version+"."+visitor).encode(),hashlib.sha256).hexdigest()
        if (version=="v1" and separator and separator2 and len(visitor)==32
                and all(char in "0123456789abcdef" for char in visitor)
                and hmac.compare_digest(expected,signature)):
            return visitor,None
    visitor=uuid.uuid4().hex
    signature=hmac.new(key,("v1."+visitor).encode(),hashlib.sha256).hexdigest()
    return visitor,f"v1.{visitor}.{signature}"


def extern_user(request:Request,settings:ClientSettings)->str:
    visitor=request.state.task_client_visitor
    digest=hmac.new(cookie_key(settings),
        f"extern-user:{settings.task_client_appid}:{visitor}".encode(),hashlib.sha256).hexdigest()
    return "anon_"+digest[:48]


def create_app(settings:ClientSettings|None=None,*,transport=None)->FastAPI:
    settings=settings or ClientSettings()
    bases=[value.rstrip("/") for value in (settings.task_client_ali_base_urls or
        [settings.task_client_ali_base_url])]
    start=settings.service_instance_index%len(bases)
    bases=bases[start:]+bases[:start]
    upstream_share=process_share(settings.task_client_upstream_global_concurrency,
        settings.service_instance_count,settings.service_instance_index)
    clients=[httpx.AsyncClient(base_url=base,timeout=30,follow_redirects=False,trust_env=False,
        limits=httpx.Limits(max_connections=upstream_share,
            max_keepalive_connections=min(upstream_share,64)),transport=transport) for base in bases]
    spool_root=settings.data_root/"tmp"/"task-client-spool"

    def validate_spool():
        if spool_root.parent.is_symlink() or spool_root.is_symlink():
            raise PermissionError("task_client_spool_invalid")
        spool_root.mkdir(mode=0o700,parents=True,exist_ok=True)
        if (not spool_root.is_dir() or spool_root.stat().st_uid != os.geteuid()
                or not os.access(spool_root, os.W_OK | os.X_OK)):
            raise PermissionError("task_client_spool_unwritable")

    validate_spool()
    admission=RequestAdmission({name:process_share(limit,settings.service_instance_count,
        settings.service_instance_index) for name,limit in {
            "upstream":settings.task_client_upstream_global_concurrency,
            "control":settings.task_client_control_global_concurrency,
            "upload":settings.task_client_upload_global_concurrency}.items()},
        wait_milliseconds=settings.request_admission_wait_milliseconds,
        retry_after_seconds=settings.request_admission_retry_after_seconds)
    resource_root=Path(os.environ.get("SANDBOX_HARNESS_RESOURCE_ROOT",Path(__file__).resolve().parents[2]/"web"))
    static=resource_root/"web"/"dist" if (resource_root/"web"/"dist"/"index.html").is_file() else resource_root/"dist"

    @asynccontextmanager
    async def lifespan(_):
        yield
        for client in clients:await client.aclose()

    app=FastAPI(title="Vela 任务中心",lifespan=lifespan)
    def admission_category(scope):
        path=scope.get("path","");method=scope.get("method","")
        if not path.startswith("/api/"):return None
        if (path=="/api/uploads" or path.startswith("/api/uploads/")) and method=="POST":return "upload"
        if path.startswith("/api/tasks/") and method in {"POST","DELETE","PATCH"}:
            return "control"
        return "upstream"
    if (static/"assets").is_dir():app.mount("/assets",StaticFiles(directory=static/"assets"),name="assets")

    @app.middleware("http")
    async def anonymous_browser_identity(request:Request,call_next):
        visitor,new_cookie=resolve_visitor(request.cookies.get(VISITOR_COOKIE),settings)
        request.state.task_client_visitor=visitor
        response=await call_next(request)
        if new_cookie:
            response.set_cookie(VISITOR_COOKIE,new_cookie,httponly=True,samesite="lax",
                secure=request.headers.get("x-forwarded-proto",request.url.scheme)=="https",
                max_age=settings.task_client_cookie_ttl_seconds,path="/")
        return response

    app.add_middleware(RequestAdmissionMiddleware,admission=admission,
        classifier=admission_category)

    @app.get("/health")
    async def health():return {"status":"ok","service":"task-client",
        "instance":{"index":settings.service_instance_index,"count":settings.service_instance_count},
        "request_admission":admission.limits}

    @app.get("/",response_class=HTMLResponse)
    async def index():
        source=(static/"index.html").read_text()
        injected=("<script>window.__TASK_CLIENT_MODE__=true;"
            f"window.__TASK_CLIENT_DEFAULT_EXTERN_USER_ID__={json.dumps(settings.task_client_default_extern_user_id)};"
            "window.__ALI_CHAT_URL__='../';"
            "</script>")
        return source.replace("<title>Vela</title>","<title>Vela 任务中心</title>").replace("</head>",injected+"</head>")

    async def forward(request:Request,ali_path:str,*,body:bytes|None=None,query:dict|None=None,
                      buffer_response:bool=False):
        write = request.method in {"POST", "PUT", "PATCH", "DELETE"}
        response = None
        try:
            response = await send_upstream(request, ali_path, body, query)
            allowed = {key:value for key,value in response.headers.items() if key.lower() in {
                "content-type","etag","x-request-id","x-trace-id","retry-after",
                "x-task-poll-after-ms","content-disposition","content-range","accept-ranges","cache-control","referrer-policy"}}
            if response.status_code==302 and "/artifacts/" in ali_path and response.headers.get("location","").startswith("https://"):
                allowed["location"]=response.headers["location"]
            if write or buffer_response or response.is_stream_consumed:
                try:
                    payload = await response.aread()
                    if response.is_success and response.status_code != 204 and (write or buffer_response):
                        receipt = json.loads(payload)
                        if not isinstance(receipt, dict):
                            raise ValueError("task_reply_invalid")
                        if request.method == "POST" and ali_path == "/internal/v1/tasks":
                            identity = receipt.get("task_id")
                            if not isinstance(identity, str) or not identity.strip():
                                raise ValueError("task_identity_missing")
                    return Response(payload,status_code=response.status_code,headers=allowed)
                finally:
                    await response.aclose()
        except (httpx.HTTPError, ValueError) as exc:
            # Only a connection failure before sending is safe to fail over.
            connected = not isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
            uncertain = write and (response is not None or connected)
            headers = {key:value for key,value in response.headers.items()
                       if key.lower() in {"x-request-id","x-trace-id"}} if response is not None else {}
            return JSONResponse({"detail":"task_delivery_unconfirmed" if uncertain else
                "service_temporarily_unavailable"}, status_code=502 if uncertain else 503, headers=headers)

        async def stream():
            try:
                async for chunk in response.aiter_raw():
                    yield chunk
            finally:
                await response.aclose()
        return StreamingResponse(stream(),status_code=response.status_code,headers=allowed)

    async def send_upstream(request, ali_path, body, query):
        if body is not None:
            return await send_signed(request, ali_path, body, query, None)
        try:
            validate_spool()
        except OSError:
            raise HTTPException(503,"task_client_spool_unavailable") from None
        with tempfile.SpooledTemporaryFile(max_size=settings.task_client_spool_memory_bytes,
                mode="w+b",dir=spool_root) as spool:
            return await send_signed(request, ali_path, body, query, spool)

    async def send_signed(request, ali_path, body, query, spool):
        if spool is not None:
            digest=hashlib.sha256()
            async for chunk in request.stream():
                digest.update(chunk);await asyncio.to_thread(spool.write,chunk)
            await asyncio.to_thread(spool.seek,0)
            data=None;body_digest=digest.hexdigest()
        else:
            data=body;body_digest=hashlib.sha256(body).hexdigest()
        values=(list(query.items()) if query is not None
            else [(key,value) for key,value in request.query_params.multi_items()
                  if key!="extern_user_id"])
        values.append(("extern_user_id",extern_user(request,settings)))
        raw_query=urlencode(values,doseq=True).encode()
        has_body=(body is not None and bool(body)) or (spool is not None and spool.seek(0,2)>0)
        if spool is not None:spool.seek(0)
        content_type=request.headers.get("content-type","").strip() if has_body else ""
        headers=signed_headers(settings,request.method,ali_path,raw_query,body or b"",content_type,
            body_sha256=body_digest)
        if etag:=request.headers.get("if-none-match"):headers["if-none-match"]=etag
        if "/artifacts/" in ali_path and request.method=="GET":
            headers["sec-fetch-dest"]=request.headers.get("sec-fetch-dest") or "document"
            for key in ("range",):
                if key in request.headers:headers[key]=request.headers[key]
        async def content():
            while True:
                chunk=await asyncio.to_thread(spool.read,1024*1024)
                if not chunk:break
                yield chunk
        response=None;connect_error=None
        for client in clients:
            if spool is not None:await asyncio.to_thread(spool.seek,0)
            upstream=client.build_request(request.method,
                ali_path+(("?"+raw_query.decode()) if raw_query else ""),
                content=(content() if spool is not None else data),headers=headers)
            try:
                response=await client.send(upstream,stream=True);break
            except (httpx.ConnectError,httpx.ConnectTimeout) as exc:
                connect_error=exc
        if response is None:
            raise connect_error or httpx.ConnectError("task_client_upstream_unavailable")
        return response

    @app.get("/api/session")
    async def session(request:Request):
        return {"ready":True,"authenticated":True,
            "user":{"username":extern_user(request,settings)}}

    @app.get("/api/catalog/harnesses")
    async def harnesses(request:Request):
        response=await forward(request,"/internal/v1/tasks/catalog",buffer_response=True)
        if response.status_code!=200:return response
        return json.loads(response.body).get("harnesses",[])

    @app.api_route("/api/tasks",methods=["GET","POST"])
    async def tasks(request:Request):
        body=await request.body()
        if request.method=="POST":
            try:value=json.loads(body or b"{}")
            except ValueError:raise HTTPException(422,"task_request_invalid")
            if not isinstance(value,dict):raise HTTPException(422,"task_request_invalid")
            value["extern_user_id"]=extern_user(request,settings)
            body=json.dumps(value,ensure_ascii=False,separators=(",",":")).encode()
        return await forward(request,"/internal/v1/tasks",body=body)

    @app.get("/api/tasks/catalog")
    async def task_catalog(request:Request):
        return await forward(request,"/internal/v1/tasks/catalog")

    @app.post("/api/uploads/{action}")
    async def transfer_part(action:str,request:Request):
        if action not in {"prepare","part","complete"}:
            raise HTTPException(404,"unknown_transfer")
        return await forward(request,"/internal/v1/tasks/uploads/"+action)

    @app.post("/api/uploads")
    async def upload(request:Request,name:str,mime:str="application/octet-stream"):
        return await forward(request,"/internal/v1/tasks/uploads",query={"name":name,"mime":mime})

    @app.api_route("/api/tasks/{task_id}/{tail:path}",methods=["GET","POST","DELETE"])
    async def task_subroute(task_id:str,tail:str,request:Request):
        return await forward(request,f"/internal/v1/tasks/{task_id}/{tail}")

    @app.api_route("/api/tasks/{task_id}",methods=["GET","DELETE"])
    async def task_route(task_id:str,request:Request):
        return await forward(request,f"/internal/v1/tasks/{task_id}")

    return app
