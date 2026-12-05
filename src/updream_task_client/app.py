from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote_from_bytes, unquote_to_bytes, urlencode

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ClientSettings(BaseSettings):
    model_config=SettingsConfigDict(env_prefix="SANDBOX_HARNESS_",env_file=None,
                                    extra="ignore",hide_input_in_errors=True)
    task_client_bind_host:str="127.0.0.1"
    task_client_bind_port:int=Field(default=24768,ge=1024,le=65535)
    task_client_ali_base_url:str="http://127.0.0.1:24767"
    task_client_appid:str=Field(min_length=1,max_length=64)
    task_client_appkey:str=Field(min_length=32,repr=False)
    task_client_default_extern_user_id:str=Field(default="internal-task-demo",min_length=1,max_length=160)


def canonical_query(raw: bytes) -> bytes:
    if not raw:return b""
    rows=[]
    for field in raw.decode("ascii").split("&"):
        key,separator,value=field.partition("=")
        encode=lambda item:quote_from_bytes(unquote_to_bytes(item),safe="-_.~")
        rows.append((encode(key),encode(value if separator else "")))
    return "&".join(f"{key}={value}" for key,value in sorted(rows)).encode()


def signed_headers(settings:ClientSettings,method:str,path:str,query:bytes,body:bytes,content_type:str):
    timestamp=str(int(time.time()));nonce=uuid.uuid4().hex
    digest=hashlib.sha256(body).hexdigest()
    signing=b"\n".join((b"UPDREAM-TASK-V1",settings.task_client_appid.encode(),
        timestamp.encode(),nonce.encode(),method.upper().encode(),path.encode(),
        canonical_query(query),content_type.encode(),digest.encode()))
    signature=hmac.new(settings.task_client_appkey.encode(),signing,hashlib.sha256).hexdigest()
    return {"appid":settings.task_client_appid,"timestamp":timestamp,"nonce":nonce,
        "content-sha256":digest,"sign":signature,
        **({"content-type":content_type} if content_type else {})}


def extern_user(request:Request,settings:ClientSettings)->str:
    value=request.headers.get("x-extern-user-id",settings.task_client_default_extern_user_id)
    if value!=value.strip() or not value or len(value)>160 or any(ord(char)<32 for char in value):
        raise HTTPException(422,"extern_user_id_required")
    return value


def create_app(settings:ClientSettings|None=None,*,transport=None)->FastAPI:
    settings=settings or ClientSettings()
    base=settings.task_client_ali_base_url.rstrip("/")
    client=httpx.AsyncClient(base_url=base,timeout=30,follow_redirects=False,trust_env=False,
        transport=transport)
    resource_root=Path(os.environ.get("SANDBOX_HARNESS_RESOURCE_ROOT",Path(__file__).resolve().parents[2]/"web"))
    static=resource_root/"web"/"dist" if (resource_root/"web"/"dist"/"index.html").is_file() else resource_root/"dist"

    @asynccontextmanager
    async def lifespan(_):
        yield
        await client.aclose()

    app=FastAPI(title="Updream Task Client",lifespan=lifespan)
    if (static/"assets").is_dir():app.mount("/assets",StaticFiles(directory=static/"assets"),name="assets")

    @app.get("/health")
    async def health():return {"status":"ok","service":"task-client"}

    @app.get("/",response_class=HTMLResponse)
    async def index():
        source=(static/"index.html").read_text()
        injected=("<script>window.__TASK_CLIENT_MODE__=true;"
            f"window.__TASK_CLIENT_DEFAULT_EXTERN_USER_ID__={json.dumps(settings.task_client_default_extern_user_id)};"
            "window.__ALI_CHAT_URL__='../';"
            "</script>")
        return source.replace("</head>",injected+"</head>")

    async def forward(request:Request,ali_path:str,*,body:bytes|None=None,query:dict|None=None):
        data=await request.body() if body is None else body
        values=(list(query.items()) if query is not None
            else [(key,value) for key,value in request.query_params.multi_items()
                  if key!="extern_user_id"])
        values.append(("extern_user_id",extern_user(request,settings)))
        raw_query=urlencode(values,doseq=True).encode()
        content_type=request.headers.get("content-type","").strip() if data else ""
        headers=signed_headers(settings,request.method,ali_path,raw_query,data,content_type)
        if etag:=request.headers.get("if-none-match"):headers["if-none-match"]=etag
        response=await client.request(request.method,ali_path+(("?"+raw_query.decode()) if raw_query else ""),
            content=data,headers=headers)
        allowed={key:value for key,value in response.headers.items() if key.lower() in {
            "content-type","etag","retry-after","x-task-poll-after-ms","content-disposition"}}
        return Response(response.content,status_code=response.status_code,headers=allowed,
            media_type=None)

    @app.get("/api/session")
    async def session(request:Request):
        return {"ready":True,"authenticated":True,
            "user":{"username":extern_user(request,settings)}}

    @app.get("/api/catalog/harnesses")
    async def harnesses(request:Request):
        response=await forward(request,"/internal/v1/tasks/catalog")
        if response.status_code!=200:return response
        return json.loads(response.body).get("harnesses",[])

    @app.api_route("/api/tasks",methods=["GET","POST"])
    async def tasks(request:Request):
        body=await request.body()
        if request.method=="POST":
            try:value=json.loads(body or b"{}")
            except ValueError:raise HTTPException(422,"task_request_invalid")
            value["extern_user_id"]=extern_user(request,settings)
            body=json.dumps(value,ensure_ascii=False,separators=(",",":")).encode()
        return await forward(request,"/internal/v1/tasks",body=body)

    @app.get("/api/tasks/catalog")
    async def task_catalog(request:Request):
        return await forward(request,"/internal/v1/tasks/catalog")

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
