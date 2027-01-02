from __future__ import annotations

from sandbox_harness.common.catalog.reference_import import BrowserImport, import_catalog, prepare_import
from sandbox_harness.common.catalog.reference_client import ReferenceClient, ReferenceQuery, MemberSelection, ReferenceSelection, ReferenceUnavailable
from sandbox_harness.common.configuration.resources import resource_path

import anyio
import httpx
import asyncio
import base64
import difflib
import hashlib
import hmac
import json
import logging
import re
import time
import unicodedata
from botocore.exceptions import ClientError
from datetime import datetime,timedelta
from contextlib import suppress
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from urllib.parse import urljoin, urlsplit
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, field_validator
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from websockets.asyncio.client import connect as websocket_connect

from sandbox_harness.common.security.auth import (AUTH_COOKIE, AccountAuth, normalize_username)
from sandbox_harness.common.security.internal_task_signing import verify_internal_task_request
from sandbox_harness.common.security.internal_task_nonce import (
    InternalTaskNonceCache,InternalTaskNonceUnavailable)
from sandbox_harness.common.catalog.job_catalog import (JobCatalog)
from sandbox_harness.common.jobs.job_coordinator import (JobCoordinator, JobGroupDraftUpdate)
from sandbox_harness.services.api.execution_graph import (ExecutionGraphProjector)
from sandbox_harness.common.catalog.execution_readiness import (ExecutionReadiness)
from sandbox_harness.common.contracts.job_contracts import (JobArtifactInput, JobGroupCreate, JobKind, JobRequest, JobView)
from sandbox_harness.common.contracts.public_errors import public_job_view, public_cleanup
from sandbox_harness.common.db.models import canonical_digest, media_draft_version, media_batch_version
from sandbox_harness.common.execution.internal_task_view import (
    internal_task_view,task_action_detail,task_actions)
from sandbox_harness.common.execution.task_projection_cache import (
    TaskProjectionCache, TaskProjectionCacheUnavailable, projection_policy_digest)
from sandbox_harness.common.execution.request_admission import (
    RequestAdmission,RequestAdmissionMiddleware,process_share)
from sandbox_harness.common.contracts.domain import TurnPriorityUpdate, TurnState
from sandbox_harness.common.contracts.errors import public_exception_code
from sandbox_harness.common.configuration.config import (
    Settings,load_persistent_workspace_policy,load_settings,sandbox_duration,
    validate_service_settings)
from sandbox_harness.common.execution.platform_components import build_platform_components
from sandbox_harness.common.observability.observability import (
    RequestLoggingMiddleware, event, telemetry,
)
from sandbox_harness.common.observability.http import (observed_async_client)
from sandbox_harness.common.contracts.domain import (Attachment, ChangePasswordRequest, ChangeUsernameRequest, Harness, InteractionResponse, LoginRequest, RegisterRequest, UpdateAccountRequest, MediaDraftCreate, MediaDraftUpdate, MediaReferenceUploadCreate, ProjectFileRename, SandboxReleaseRequest, ThreadCreate, ThreadRead, TurnCreate, TurnInputCreate, TERMINAL, valid_attachment_name, now)
from sandbox_harness.services.api.document_preview import (is_presentation, presentation_pdf)
from sandbox_harness.common.catalog.media_references import (inspect_reference, resolve_media_references)
from sandbox_harness.common.artifacts.artifact_gateway import MimeRegistry
from sandbox_harness.common.catalog.provider_preflight import (ProviderPreflight)
from sandbox_harness.common.storage.objects import object_store
from sandbox_harness.common.contracts.sandbox_contracts import SandboxProviderError
from sandbox_harness.common.execution.sandbox_inspector import (SandboxInspector, websocket_endpoint_headers)
from sandbox_harness.common.user_skill_import import (unpack_user_skill,validate_user_skill_entry,
    validate_user_skill_file)
from sandbox_harness.common.contracts.sandbox_contracts import (SandboxProviderError)
from sandbox_harness.common.sites.site_bundle import (safe_site_path)
from sandbox_harness.services.api.transfers import Transfers
from sandbox_harness.services.api.sessions import (COOKIE, Sessions, LoginWindow)

logger = logging.getLogger(__name__)


def encode_task_list_cursor(created_at,id):
    value=json.dumps([created_at.isoformat(),id],separators=(",",":")).encode()
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def decode_task_list_cursor(value):
    try:
        raw=base64.urlsafe_b64decode(value+"="*(-len(value)%4))
        created_at,identity=json.loads(raw)
        timestamp=datetime.fromisoformat(created_at)
        if not re.fullmatch(r"[0-9a-f]{32}",identity):raise ValueError
        return timestamp,identity
    except (ValueError,TypeError,json.JSONDecodeError,UnicodeDecodeError):
        raise ValueError("task_list_cursor_invalid") from None


def distinct_chat_attachments(items: list[Attachment]) -> list[Attachment]:
    """Resolve browser upload names before the strict Turn path validator runs."""
    if any(not valid_attachment_name(item.name) for item in items):
        raise ValueError("Invalid attachment filename")
    def key(name: str) -> str:
        return unicodedata.normalize("NFC", name)
    reserved = {key(item.name) for item in items}
    if len(reserved) == len(items):
        return items
    used = set()
    result = []
    for item in items:
        if key(item.name) in used:
            dot = item.name.rfind(".")
            stem, extension = (item.name[:dot], item.name[dot:]) if dot > 0 else (item.name, "")
            for number in range(2, len(items) + 2):
                suffix = f" ({number})"
                ext = extension.encode()[:255 - len(suffix) - 4].decode(errors="ignore")
                available = 255 - len(suffix) - len(ext.encode())
                name = stem.encode()[:available].decode(errors="ignore") + suffix + ext
                if key(name) not in used and key(name) not in reserved:
                    item = item.model_copy(update={"name": name})
                    break
        used.add(key(item.name))
        result.append(item)
    return result


class ChatTurnCreate(TurnCreate):
    _number_names = field_validator("attachments")(distinct_chat_attachments)


class ChatTurnInputCreate(TurnInputCreate):
    _number_names = field_validator("attachments")(distinct_chat_attachments)


class InternalTaskCreate(TurnCreate):
    model_config = ConfigDict(extra="forbid")
    extern_user_id: str | None = Field(default=None, min_length=1, max_length=160)
    title: str | None = Field(default=None, min_length=1, max_length=80)
    priority: int | None = Field(default=None, ge=1, le=32)
    operation: JobRequest | None = None
    input_roles: dict[str, str] = Field(default_factory=dict, max_length=64)
    deliverables: tuple[str,...] = Field(default=(),max_length=64)

    @field_validator("title")
    @classmethod
    def normalize_title(cls,value):
        if value is None:return None
        value=value.strip()
        if not value or any(ord(character)<32 for character in value):
            raise ValueError("task_title_invalid")
        return value

    @field_validator("deliverables")
    @classmethod
    def validate_deliverables(cls,value):
        if len(set(value))!=len(value) or any(not valid_attachment_name(name) for name in value):
            raise ValueError("task_deliverables_invalid")
        return value


class InternalTaskDecision(InteractionResponse):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(pattern=r"^[0-9a-f]{64}$")


class InternalTaskResume(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pause_generation: int = Field(ge=1)


class UserSkillCreate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    slug:str=Field(pattern=r"^[a-z](?:[a-z0-9-]{0,62}[a-z0-9])?$")
    name:str=Field(min_length=1,max_length=120)
    description:str=Field(min_length=1,max_length=500)

    @field_validator("name","description")
    @classmethod
    def normalize_user_skill_text(cls,value):
        value=value.strip()
        if not value or any(ord(character)<32 and character not in "\n\t" for character in value):
            raise ValueError("user_skill_text_invalid")
        return value


class UserSkillUpdate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    name:str|None=Field(default=None,min_length=1,max_length=120)
    description:str|None=Field(default=None,min_length=1,max_length=500)
    default_enabled:bool|None=None


class UserSkillUrlImport(BaseModel):
    model_config=ConfigDict(extra="forbid")
    url:str=Field(min_length=8,max_length=2000)


def public_job_response(value):
    if isinstance(value,JobView):return public_job_view(value)
    if isinstance(value,dict):
        return {key:([public_job_response(item) for item in item_value]
            if key=="jobs" and isinstance(item_value,list) else public_job_response(item_value)
            if isinstance(item_value,JobView) else item_value) for key,item_value in value.items()}
    return value


def transcript_delta(items, base: str) -> dict:
    """Indices refer only to the caller's previous page. Always read and authorize first."""
    tokens = base.split(",") if base else []
    if len(tokens) > 240 or any(not re.fullmatch(r"[A-Za-z0-9_-]{22}", t) for t in tokens):
        tokens = []
    previous = {token: index for index,token in enumerate(tokens)}
    rows = []
    revisions = []
    for item in items:
        raw = item.model_dump_json().encode()
        digest = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()[:16]).decode().rstrip("=")
        revisions.append(digest)
        rows.append(previous[digest] if digest in previous else item)
    return {"rows":rows, "revisions":revisions}


def web_distribution_digest(root: Path) -> str:
    files=sorted(path for path in root.rglob("*") if path.is_file())
    if not files:raise ValueError("Frontend distribution is empty")
    digest=hashlib.sha256()
    for path in files:
        relative=path.relative_to(root).as_posix().encode()
        digest.update(len(relative).to_bytes(4,"big"));digest.update(relative)
        size=path.stat().st_size;digest.update(size.to_bytes(8,"big"))
        with path.open("rb") as stream:
            for chunk in iter(lambda:stream.read(1024*1024),b""):digest.update(chunk)
    return digest.hexdigest()

SAFE_INLINE_MIMES = {
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/bmp", "image/svg+xml",
    "text/plain", "application/pdf", "model/gltf-binary",
}
MAX_AVATAR_BYTES = 5 * 1024 * 1024
ISOLATED_SITE_STORAGE_SHIM = b'''<script>(()=>{const makeStorage=()=>{const values=Object.create(null);return Object.freeze({getItem:key=>Object.prototype.hasOwnProperty.call(values,String(key))?values[String(key)]:null,setItem:(key,value)=>{values[String(key)]=String(value)},removeItem:key=>{delete values[String(key)]},clear:()=>{for(const key of Object.keys(values))delete values[key]},key:index=>Object.keys(values)[Number(index)]??null,get length(){return Object.keys(values).length}})};for(const name of ["localStorage","sessionStorage"]){try{window[name].getItem("__updream_storage_probe__")}catch{Object.defineProperty(window,name,{value:makeStorage(),configurable:false})}}window.__updreamStorageMode="isolated-memory"})();</script>'''


def isolated_site_html(data: bytes) -> bytes:
    return ISOLATED_SITE_STORAGE_SHIM + data


def isolated_site_etag(source_sha256: str) -> str:
    return hashlib.sha256((source_sha256 + ":isolated-storage").encode()).hexdigest()


def writable_username(value: str) -> str:
    """Expose format errors only for registration and authenticated edits."""
    try:
        return normalize_username(value)
    except ValueError as exc:
        raise HTTPException(422, "invalid_username") from exc


async def account_validation_error(request: Request, exc: RequestValidationError):
    # Framework validation details may include the rejected password or entire body.
    path = getattr(request.scope.get("route"), "path", "")
    if not path.startswith("/api/auth/"):
        return await request_validation_exception_handler(request, exc)
    codes = {
        "username": "invalid_username",
        "password": "invalid_login_password" if path == "/api/auth/login" else "invalid_password",
        "new_password": "invalid_password",
        "current_password": "invalid_current_password",
        "priority": "turn_priority_invalid",
    }
    code = "invalid_account_request"
    for error in exc.errors():
        loc = error.get("loc", ())
        if len(loc) == 2 and loc[0] == "body" and loc[1] in codes:
            code = codes[loc[1]]
            break
        if path == "/api/auth/profile" and tuple(loc) == ("body",) and error["type"] == "value_error":
            code = "profile_change_required"
    return JSONResponse({"detail": code}, status_code=422)


def avatar_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"): return "image/png"
    if data.startswith(b"\xff\xd8\xff"): return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")): return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP": return "image/webp"
    raise ValueError("Avatar must be PNG, JPEG, WebP or GIF")


def valid_filename(value: str) -> bool:
    return valid_attachment_name(value)


def content_disposition(filename: str, *, inline: bool) -> str:
    fallback = "".join(character if character.isascii() and (character.isalnum() or character in "._-")
        else "_" for character in filename).strip("._") or "download"
    kind = "inline" if inline else "attachment"
    return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


def sandbox_preview_target(endpoint: str, path: str, query: str = "") -> str:
    target = urljoin(endpoint.rstrip("/") + "/", path.lstrip("/"))
    return target + ("?" + query if query else "")


def requested_byte_range(value: str, size: int) -> tuple[int, int] | None:
    if not value:
        return None
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", value.strip())
    if not match or size <= 0:
        raise ValueError("invalid_byte_range")
    first, last = match.groups()
    if not first:
        suffix = int(last or 0)
        if suffix <= 0:
            raise ValueError("invalid_byte_range")
        return max(0, size - suffix), size - 1
    start = int(first); end = int(last) if last else size - 1
    if start >= size or end < start:
        raise ValueError("invalid_byte_range")
    return start, min(end, size - 1)


async def limited_body(request: Request, maximum: int) -> bytes:
    raw_length = request.headers.get("content-length")
    if raw_length:
        try:
            if int(raw_length) > maximum:
                raise HTTPException(413, "Request body exceeds byte limit")
        except ValueError as exc:
            raise HTTPException(400, "Invalid Content-Length") from exc
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > maximum:
            raise HTTPException(413, "Request body exceeds byte limit")
        data.extend(chunk)
    return bytes(data)


def managed_project_path(value: str, *, upload: bool = False) -> str:
    path = PurePosixPath(value)
    allowed = {"assets"} if upload else {"assets", "artifacts"}
    if path.is_absolute() or len(path.parts) < 2 or path.parts[0] not in allowed or any(
        part in {"", ".", ".."} for part in path.parts
    ):
        raise ValueError("Invalid managed project path")
    return path.as_posix()


def components(settings: Settings):
    value=build_platform_components(settings,execution_enabled=False,
        object_store_factory=object_store)
    return (value.store,value.objects,value.pool,value.catalog,value.discovery,
        value.media_catalog,value.broker)


def create_app(settings: Settings | None = None, *, task_projection_cache_override=None) -> FastAPI:
    settings = settings or load_settings()
    validate_service_settings(settings)
    references=ReferenceClient.configured("api")
    store, objects, pool, catalog, discovery, media_catalog, broker = components(settings)
    workspace_policy=load_persistent_workspace_policy(settings)
    job_catalog_raw = settings.job_catalog_path.read_text()
    job_catalog = JobCatalog.from_json(job_catalog_raw,
        expected_digest=(settings.job_catalog_digest or hashlib.sha256(job_catalog_raw.encode()).hexdigest()))
    catalog.job_catalog = job_catalog
    readiness=ExecutionReadiness.from_settings(settings,job_catalog)
    provider_preflight=ProviderPreflight(store,objects,media_catalog)
    job_coordinator = JobCoordinator(store, job_catalog, profile_resolver=catalog.profile_resolver,
        draft_ttl_seconds=settings.media_draft_ttl_seconds,readiness=readiness,
        provider_preflight=provider_preflight)
    execution_graph = ExecutionGraphProjector(store)
    sessions = Sessions(settings.session_signing_key)
    account_auth = AccountAuth(store, settings.auth_session_ttl_seconds)
    inspector = SandboxInspector(settings, store, objects, pool, broker.runtime, broker)
    login_window = LoginWindow(store.core.events,single_process=settings.service_instance_count==1)
    projection_redis_url=settings.task_projection_redis_url or settings.redis_url
    task_projection_cache = task_projection_cache_override or (TaskProjectionCache(
        projection_redis_url,settings.redis_prefix,policy_digest=projection_policy_digest(settings),
        failure_threshold=settings.task_projection_redis_failure_threshold,
        circuit_seconds=settings.task_projection_redis_circuit_seconds,
        terminal_status_ttl_seconds=settings.task_status_terminal_ttl_seconds)
        if settings.task_projection_enabled and projection_redis_url else None)
    nonce_redis_url=settings.internal_task_nonce_redis_url or settings.redis_event_url or settings.redis_url
    task_nonce_cache=InternalTaskNonceCache(nonce_redis_url,settings.redis_prefix) if nonce_redis_url else None
    transfers=Transfers(settings,objects)
    admission=RequestAdmission({name:process_share(limit,settings.service_instance_count,
        settings.service_instance_index) for name,limit in {
            "read":settings.api_read_global_concurrency,
            "create":settings.api_task_create_global_concurrency,
            "control":settings.api_control_global_concurrency,
            "upload":settings.api_upload_global_concurrency,
            "download":settings.browser_download_global_concurrency,
            "debug":settings.api_debug_global_concurrency}.items()},
        wait_milliseconds=settings.request_admission_wait_milliseconds,
        retry_after_seconds=settings.request_admission_retry_after_seconds)
    user_skill_imports=asyncio.Semaphore(settings.user_skill_import_concurrency)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await store.initialize()
        await pool.restore_allocation_capacity(
            await store.core.ownership.capacity_obligations())
        app.state.required_tasks = {}
        app.state.pool_status = "external"
        app.state.execution_backend_available = True
        app.state.pool_attempts = 0
        app.state.pool_last_error = ""
        app.state.media_outbox_status = "external"
        app.state.media_outbox_last_error = ""
        app.state.media_outbox_failures = 0
        if task_projection_cache:
            try:
                await task_projection_cache.initialize()
            except TaskProjectionCacheUnavailable as exc:
                event("task.projection.api_cache_unavailable", level=30, exc=exc)
        if task_nonce_cache:
            try:await task_nonce_cache.initialize()
            except InternalTaskNonceUnavailable as exc:
                event("task.nonce.cache_unavailable",level=30,exc=exc)
        cleanup = asyncio.create_task(transfers.sweeper()) if transfers.available() else None
        yield
        if cleanup:
            cleanup.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup
        if task_nonce_cache:await task_nonce_cache.close()
        if task_projection_cache:
            await task_projection_cache.close()
        await broker.close()
        await pool.close(preserve_sandbox_keys=await store.active_sandbox_keys())
        await pool.backend.aclose()
        await store.close()

    app = FastAPI(title="Vela", lifespan=lifespan)
    app.add_exception_handler(RequestValidationError, account_validation_error)
    app.add_middleware(RequestLoggingMiddleware,service="api")
    def admission_category(scope)->str:
        path=scope.get("path","");method=scope.get("method","")
        if "/execution-graph" in path or "/activities" in path:return "debug"
        if "/user-skills/" in path and ("/draft/files/" in path
                or path.endswith("/draft/import")) and method in {"POST","PUT"}:return "upload"
        if path.endswith("/install-user-skill") and method=="POST":return "upload"
        if method=="GET" and ("/artifacts/" in path or "/attachments/" in path or path.startswith("/api/project-files/")):return "download"
        if method=="POST" and (path.endswith(("/uploads","/project-files")) or "/uploads/" in path):return "upload"
        if path in {"/api/tasks","/internal/v1/tasks"} and method=="POST":return "create"
        if method=="DELETE" or any(token in path for token in (
                "/cancel","/pause","/resume","/respond","/stop-all","/release",
                "/archive","/unarchive","/rollback","/unpublish","/interactions/")):
            return "control"
        if method in {"POST","PUT","PATCH"}:return "create"
        return "read"
    app.state.settings = settings
    app.state.store = store
    app.state.objects = objects
    app.state.pool = pool
    app.state.broker = broker
    app.state.account_auth = account_auth
    app.state.inspector = inspector
    app.state.job_coordinator = job_coordinator
    app.state.execution_graph = execution_graph
    app.state.task_projection_cache = task_projection_cache
    app.state.task_nonce_cache = task_nonce_cache
    app.state.request_admission = admission

    def cookie_path(request: Request) -> str:
        prefix = request.headers.get("x-forwarded-prefix", "").rstrip("/")
        return (prefix or "") + "/"

    # Both routes belong to this app. Never widen a session cookie to the
    # shared host root, which also serves unrelated applications.
    legacy_path = "/sandbox-harness-platform-parallel-ali/"
    vela_path = "/vela/"

    def secure_cookie(request: Request) -> bool:
        return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"

    @app.middleware("http")
    async def browser_identity(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if origin and urlsplit(origin).netloc != request.headers.get("host"):
                return JSONResponse({"detail": "Cross-site operations are not accepted"}, status_code=403)
        if request.url.path == "/internal/v1/tasks" or request.url.path.startswith("/internal/v1/tasks/"):
            try:
                appid, body_digest = await verify_internal_task_request(
                    task_nonce_cache or store, settings.internal_task_clients, request)
            except InternalTaskNonceUnavailable:
                return JSONResponse({"detail":"task_nonce_service_unavailable"},status_code=503,
                    headers={"Cache-Control":"no-store","Retry-After":"2"})
            except ValueError as exc:
                return JSONResponse({"detail": public_exception_code(exc, "task_signature_invalid")}, status_code=401,
                                    headers={"Cache-Control": "no-store"})
            request.state.task_appid = appid
            request.state.task_body_digest = body_digest
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            return response
        ingress = request.headers.get("x-updream-ingress", "direct").strip().lower()
        # Only the trusted direct listener permits anonymous sessions.
        if ingress != "direct": ingress = "wj"
        path = cookie_path(request)
        # On first entry the browser only sends the old path-scoped cookies
        # to the old path. Resolve them there before issuing a new identity.
        if (path == vela_path and request.method == "GET" and request.url.path == "/api/session"
                and not request.cookies.get(AUTH_COOKIE) and not request.cookies.get(COOKIE)):
            return Response(status_code=307, headers={"Location":legacy_path+"api/session",
                "Cache-Control":"no-store"})
        # Only the public distribution mount is identity independent. Keep
        # admission, security headers and StaticFiles path checks in force.
        public_asset = (request.method in {"GET", "HEAD"} and
                        re.fullmatch(r"/assets/[A-Za-z0-9_-][A-Za-z0-9_.-]*", request.scope["path"]))
        account, auth_token_hash = (None, "") if public_asset else await account_auth.resolve(request.cookies.get(AUTH_COOKIE))
        if public_asset or request.url.path == "/api/health" or request.url.path.startswith("/sites/"):
            owner_id, token, new_session = "", "", False
        elif account:owner_id, token, new_session = account.owner_id, "", False
        elif ingress == "wj":owner_id, token, new_session = "", "", False
        else:
            owner_id, token, new_session = sessions.resolve(request.cookies.get(COOKIE))
            if not await store.accounts.guest_owner_available(owner_id):
                new_session = False
                request.state.guest_principal_claimed = True
        request.state.ingress = ingress
        request.state.account = account
        # Task principals also set owner_id, but only this path resolves browser sessions.
        request.state.browser_owner_id = owner_id
        request.state.auth_token_hash = auth_token_hash
        request.state.owner_id = owner_id
        public_auth = request.url.path in {"/api/health", "/api/session", "/api/auth/login", "/api/auth/register"}
        if (getattr(request.state, "guest_principal_claimed", False)
                and request.url.path.startswith("/api/") and not public_auth
                and not request.url.path.startswith("/api/auth/registrations/")):
            return JSONResponse({"detail":"anonymous_principal_claimed"}, status_code=401,
                headers={"Cache-Control":"no-store"})
        if ingress == "wj" and not account and request.url.path.startswith("/api/") and not public_auth:
            return JSONResponse({"detail":"authentication_required"},status_code=401,
                headers={"Cache-Control":"no-store"})
        response = await call_next(request)
        if new_session and not (path == vela_path and request.url.path == "/"):
            response.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=secure_cookie(request),
                max_age=365 * 86400, path=cookie_path(request))
        if path in (legacy_path, vela_path):
            other = vela_path if path == legacy_path else legacy_path
            # Mirror only our own login, logout and anonymous cookie changes.
            for header in response.headers.getlist("set-cookie"):
                if header.startswith((COOKIE + "=", AUTH_COOKIE + "=")) and f"Path={path}" in header:
                    response.headers.append("set-cookie",header.replace(f"Path={path}",f"Path={other}",1))
            if path == legacy_path and request.url.path == "/api/session":
                if account:
                    response.set_cookie(AUTH_COOKIE,request.cookies[AUTH_COOKIE],httponly=True,
                        secure=secure_cookie(request),samesite="lax",path=vela_path,
                        max_age=settings.auth_session_ttl_seconds)
                elif not new_session and token and not getattr(request.state,"guest_principal_claimed",False):
                    response.set_cookie(COOKIE,token,httponly=True,secure=secure_cookie(request),
                        samesite="lax",path=vela_path,max_age=365*86400)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        elif request.url.path == "/":
            response.headers["Cache-Control"] = "no-store, max-age=0"
        elif request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response

    # Registered after identity so this pure ASGI layer is outermost and the
    # slot covers authentication, the endpoint and the final response byte.
    app.add_middleware(RequestAdmissionMiddleware,admission=admission,
        classifier=admission_category)

    @app.get("/api/health")
    async def health():
        if settings.model_catalog_discovery:
            discovery.load_snapshot(trust_freshness=True)
        try:
            await asyncio.wait_for(store.healthcheck(),timeout=1)
            database={"available":True,"error":""}
        except Exception as exc:
            database={"available":False,"error":type(exc).__name__}
        try:platform=await store.core.platform_leader_status("platform-coordinator")
        except Exception:platform={"active":False,"owner":"","generation":0,"expires_at":None}
        if platform.get("expires_at"):
            platform={**platform,"expires_at":platform["expires_at"].isoformat()}
        ready=database["available"]
        payload = {"status":"ok" if ready and platform["active"] else "degraded",
                   "backend":settings.backend,
                   "execution_backend_available":platform["active"],
                   "web_dist_digest":app.state.web_dist_digest,
                   "database":database,"platform_worker":platform,
                   "instance":{"index":settings.service_instance_index,
                       "count":settings.service_instance_count},
                   "request_admission":admission.limits,
                   "broker": broker.status(),
                   "model_catalog": discovery.status(),"observability":telemetry().status() if telemetry() else {"enabled":False}}
        return JSONResponse(payload,status_code=200 if ready else 503)


    imports=JobCoordinator(store,import_catalog(),draft_ttl_seconds=settings.media_draft_ttl_seconds)

    def account_owner(request: Request) -> str:
        account = getattr(request.state, "account", None)
        return account.owner_id if account else ""

    def reference_access(request: Request) -> bool:
        owner = request.state.owner_id
        return (owner == getattr(request.state, "browser_owner_id", "")
                and references.admit(owner, account_owner=account_owner(request)))

    @app.post("/api/threads/{thread_id}/references/import")
    async def reference_import(thread_id:str, value:BrowserImport, request:Request):
        owner=request.state.owner_id
        if not reference_access(request) or not await store.get_visible_thread(thread_id,owner):
            raise HTTPException(404,"reference_unavailable")
        turn=await store.get_turn_for_owner(value.turn_id,owner)
        if not turn or turn.thread_id!=thread_id:
            raise HTTPException(404,"reference_unavailable")
        try:
            return await prepare_import(references,imports,owner,thread_id,value.turn_id,value,manual=True)
        except ReferenceUnavailable as exc:
            if exc.args == ("reference_cursor_stale",):
                raise HTTPException(409, "reference_cursor_stale") from None
            raise HTTPException(503, "reference_unavailable") from None
        except (ValueError, RuntimeError):
            raise HTTPException(409, "request_conflict") from None

    @app.post("/api/threads/{thread_id}/references/preview")
    async def reference_preview(thread_id:str,value:MemberSelection,request:Request):
        owner=request.state.owner_id
        if not reference_access(request) or not await store.get_visible_thread(thread_id,owner):
            raise HTTPException(404,"reference_unavailable")
        try:
            data=await references.preview(owner,thread_id,value)
        except ReferenceUnavailable as exc:
            if exc.args==("reference_cursor_stale",):
                raise HTTPException(409,"reference_cursor_stale") from None
            raise HTTPException(503,"reference_unavailable") from None
        return Response(data,media_type="image/jpeg",
                        headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})

    @app.post("/api/threads/{thread_id}/references/resolve")
    async def reference_resolve(thread_id:str, value:ReferenceSelection, request:Request):
        return await reference_read(thread_id,value,request)

    @app.post("/api/threads/{thread_id}/references/search")
    async def reference_search(thread_id:str, value:ReferenceQuery, request:Request):
        return await reference_read(thread_id,value,request)

    async def reference_read(thread_id, value, request):
        owner=request.state.owner_id
        if not reference_access(request) or not await store.get_visible_thread(thread_id,owner):
            raise HTTPException(404,"reference_unavailable")
        try:
            read=references.resolve if isinstance(value,ReferenceSelection) else references.search
            return await read(owner,thread_id,value)
        except ReferenceUnavailable as exc:
            if exc.args==("reference_cursor_stale",):
                raise HTTPException(409,"reference_cursor_stale") from None
            raise HTTPException(503,"reference_unavailable") from None

    @app.get("/api/catalog/harnesses")
    async def harness_catalog():
        if settings.model_catalog_discovery:
            discovery.load_snapshot(trust_freshness=True)
        return catalog.public()

    @app.get("/api/catalog/media")
    async def media_catalog_route(kind: str | None = None):
        if kind is not None and kind not in {"image", "video", "audio", "model3d"}:
            raise HTTPException(422, "Invalid media kind")
        return {"models": media_catalog.public(kind)}

    @app.get("/api/catalog/execution")
    async def execution_catalog():
        return catalog.public_execution_metadata(await readiness.snapshot())

    @app.post("/api/job-group-drafts")
    async def prepare_job_group(value: JobGroupCreate, request: Request):
        thread = await store.get_visible_thread(value.thread_id, request.state.owner_id)
        turn = await store.get_turn_for_owner(value.origin_turn_id, request.state.owner_id)
        if not thread or not turn or turn.thread_id != thread.id:
            raise HTTPException(404, "Thread or origin Turn not found")
        try:
            return await job_coordinator.prepare_group(request.state.owner_id, value)
        except (KeyError, ValueError) as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid")) from exc
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict")) from exc

    def confirmation_version(request: Request) -> str:
        # Signed task decisions already carry the version inside the authenticated body.
        version = getattr(request.state, "confirmation_version", None) or request.headers.get("X-Draft-Version", "")
        if not re.fullmatch(r"[0-9a-f]{64}", version):
            raise HTTPException(409, "draft_digest_conflict")
        return version

    @app.get("/api/job-group-drafts/{draft_id}")
    async def get_job_group_draft(draft_id: str, request: Request):
        value = await store.get_job_group_draft(draft_id, request.state.owner_id)
        if not value:
            raise HTTPException(404, "JobGroupDraft not found")
        frozen = await store.get_job_group_draft_request(draft_id, request.state.owner_id)
        if not frozen or frozen.request_digest != value.request_digest:
            raise HTTPException(409, "draft_digest_conflict")
        return {**value.model_dump(mode="json"), "jobs": [job.model_dump(mode="json") for job in frozen.jobs]}

    @app.get("/api/threads/{thread_id}/job-group-drafts")
    async def list_job_group_drafts(thread_id: str, request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        return await _list_job_group_drafts(thread_id,request)

    async def _list_job_group_drafts(thread_id,request):
        result = []
        for draft, frozen in await store.list_job_group_drafts(thread_id, request.state.owner_id, with_requests=True):
            result.append({**draft.model_dump(mode="json"),
                "jobs": [job.model_dump(mode="json") for job in frozen.jobs]})
        return result

    @app.patch("/api/job-group-drafts/{draft_id}")
    async def edit_job_group_draft(draft_id: str, value: JobGroupDraftUpdate, request: Request):
        try:
            return await job_coordinator.edit_group(draft_id, request.state.owner_id, value)
        except KeyError as exc:
            raise HTTPException(404, public_exception_code(exc,"resource_not_found")) from exc
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid")) from exc
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict")) from exc

    @app.post("/api/job-group-drafts/{draft_id}/confirm")
    async def confirm_job_group_draft(draft_id: str, request: Request):
        try:
            coordinator=job_coordinator
            frozen=await store.get_job_group_draft_request(draft_id,request.state.owner_id)
            if frozen and any(job.adapter in {"reference.import","reference.discover","reference.clip"} for job in frozen.jobs):
                if not reference_access(request):
                    raise HTTPException(409,"reference_unavailable")
                if any(job.adapter=='reference.clip' for job in frozen.jobs) and 'bilibili' not in references.switch.search_sources():
                    raise HTTPException(409,"reference_unavailable")
                if any(job.adapter=='reference.discover' and
                       job.parameters.get('source') not in references.switch.search_sources() for job in frozen.jobs):
                    raise HTTPException(409,"reference_unavailable")
                coordinator=imports
            return public_job_response(await coordinator.confirm_group(
                draft_id, request.state.owner_id, expected_digest=confirmation_version(request)))
        except KeyError as exc:
            raise HTTPException(404, public_exception_code(exc,"resource_not_found")) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict")) from exc

    @app.post("/api/job-group-drafts/{draft_id}/reject")
    async def reject_job_group_draft(draft_id: str, request: Request):
        try:
            return await job_coordinator.reject_group(draft_id, request.state.owner_id)
        except KeyError as exc:
            raise HTTPException(404, public_exception_code(exc,"resource_not_found")) from exc
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict")) from exc

    @app.get("/api/job-groups/{group_id}")
    async def get_job_group(group_id: str, request: Request):
        group = await store.get_job_group_for_owner(group_id, request.state.owner_id)
        if not group:
            raise HTTPException(404, "JobGroup not found")
        return {"group": group, "jobs":[public_job_view(value) for value in
            await store.list_jobs_for_group(group.id, request.state.owner_id)]}

    @app.post("/api/job-groups/{group_id}/cancel")
    async def cancel_job_group(group_id: str, request: Request):
        try:
            return {"jobs":[public_job_view(value) for value in
                await job_coordinator.cancel_group(group_id, request.state.owner_id)]}
        except KeyError as exc:
            raise HTTPException(404, public_exception_code(exc,"resource_not_found")) from exc

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str, request: Request):
        value = await store.get_job_for_owner(job_id, request.state.owner_id)
        if not value:
            raise HTTPException(404, "Job not found")
        return {**public_job_view(value),
            "cleanup":public_cleanup(await store.get_job_cleanup(job_id),job_id)}

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str, request: Request):
        try:
            return public_job_view(await job_coordinator.cancel_job(job_id, request.state.owner_id))
        except KeyError as exc:
            raise HTTPException(404, public_exception_code(exc,"resource_not_found")) from exc

    @app.post("/api/threads/{thread_id}/media/reference-uploads")
    async def create_media_reference_upload(thread_id: str, value: MediaReferenceUploadCreate,
                                            request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        try:
            prepared = await asyncio.to_thread(objects.prepare_media_upload, kind=value.kind,
                digest=value.sha256, mime=value.mime, size=value.size, expires_seconds=900)
            upload = await store.create_media_reference_upload(request.state.owner_id, thread_id, value,
                object_key=prepared["object_key"], public_url=prepared["public_url"],
                expires_at=now() + timedelta(minutes=15))
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        return {**upload.model_dump(mode="json"), "upload": {"method": "PUT",
            "url": prepared["put_url"], "headers": prepared["headers"]}}

    @app.post("/api/media/reference-uploads/{upload_id}/complete")
    async def complete_media_reference_upload(upload_id: str, request: Request):
        upload = await store.get_media_reference_upload(upload_id, request.state.owner_id)
        if not upload:
            raise HTTPException(404, "Media reference upload not found")
        if upload.status == "completed":
            return upload
        if upload.status != "pending":
            raise HTTPException(409, "Media reference upload expired")
        try:
            head = await asyncio.to_thread(objects.head_media_upload, upload.object_key)
            metadata = head["metadata"]
            if (head["size"] != upload.size or head["mime"] != upload.mime
                    or metadata.get("sha256") != upload.sha256
                    or metadata.get("size") != str(upload.size) or metadata.get("kind") != upload.kind):
                raise ValueError("Uploaded BOSS object metadata does not match the upload ticket")
            await asyncio.to_thread(objects.verify_media_upload, upload.object_key,
                digest=upload.sha256, expected_size=upload.size)
            object_ref = await asyncio.to_thread(objects.promote_media_upload,
                upload.object_key, upload.sha256)
            data = await asyncio.to_thread(objects.get, object_ref, maximum=upload.size)
            role = {"image":"reference_image","video":"reference_video","audio":"reference_audio"}[upload.kind]
            inspected = await asyncio.to_thread(inspect_reference, data, role, upload.name)
            if inspected["mime"] != upload.mime:
                raise ValueError("Uploaded media content does not match the declared MIME")
            project_file, _ = await store.register_project_file(upload.thread_id,
                path="assets/" + upload.name, source_type="upload", source_turn_id="",
                sha256=upload.sha256, size=upload.size, mime=upload.mime, object_ref=object_ref)
            await store.ensure_media_reference_asset({"sha256": upload.sha256, "kind": upload.kind,
                "mime": upload.mime, "size": upload.size, "object_ref": object_ref},
                object_key=upload.object_key, public_url=upload.public_url, boss_status="active")
            return await store.finish_media_reference_upload(upload.id, request.state.owner_id,
                project_file.id)
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        except ClientError as exc:
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            raise HTTPException(409 if status == 404 else 502,
                "BOSS upload is not available" if status == 404 else "BOSS verification failed")

    @app.post("/api/threads/{thread_id}/media/drafts")
    async def create_media_draft(thread_id: str, value: MediaDraftCreate, request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        try:
            spec = media_catalog.resolve(value.kind, value.model)
            references = await resolve_media_references(store, objects, thread_id,
                request.state.owner_id, value.references)
            media_catalog.validate_parameters(value.kind, value.model, value.parameters,
                generation_mode=value.generation_mode, references=references)
        except KeyError:
            raise HTTPException(422, "Media model is not enabled")
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        try:
            result, _ = await store.create_media_draft(request.state.owner_id, thread_id, value,
                expires_at=now() + timedelta(seconds=settings.media_draft_ttl_seconds), provider_spec=spec,
                reference_snapshots=references)
            return {**result.model_dump(mode="json"), "request_digest":media_draft_version(result)}
        except KeyError:
            raise HTTPException(404, "Media Turn not found")
        except SandboxProviderError as exc:
            raise HTTPException(409, exc.error_code)
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.get("/api/media/drafts/{draft_id}")
    async def get_media_draft(draft_id: str, request: Request):
        value = await store.get_media_draft(draft_id, request.state.owner_id)
        if not value: raise HTTPException(404, "Media draft not found")
        if value.turn_id:
            batch=await store.media_batch_status(value.turn_id,request.state.owner_id)
            value=value.model_copy(update={"confirmable":bool(batch and
                batch["status"] in {"sealed","delivering","continued"})})
        return {**value.model_dump(mode="json"), "request_digest":media_draft_version(value)}

    @app.get("/api/threads/{thread_id}/media/drafts")
    async def list_media_drafts(thread_id: str, request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        return await _list_media_drafts(thread_id,request)

    async def _list_media_drafts(thread_id,request):
        values=await store.list_media_drafts(thread_id, request.state.owner_id)
        statuses = await store.media_batch_states(thread_id, request.state.owner_id)
        groups = {}
        for value in values:
            if value.turn_id:
                groups.setdefault(value.turn_id, []).append(value)
        versions = {key:media_batch_version(key, rows) for key,rows in groups.items()}
        return [{**value.model_dump(mode="json"), "request_digest":media_draft_version(value),
            "batch_digest":versions.get(value.turn_id, ""),
            "confirmable":not value.turn_id or statuses.get(value.turn_id, {}).get("status") in {"sealed","delivering","continued"}}
            for value in values]

    @app.patch("/api/media/drafts/{draft_id}")
    async def update_media_draft(draft_id: str, value: MediaDraftUpdate, request: Request):
        current = await store.get_media_draft(draft_id, request.state.owner_id)
        if not current: raise HTTPException(404, "Media draft not found")
        snapshot = await store.get_media_draft_snapshot(draft_id, request.state.owner_id)
        model = value.model or current.model
        generation_mode = value.generation_mode or current.generation_mode
        parameters = value.parameters if value.parameters is not None else current.parameters
        try:
            references = (await resolve_media_references(store, objects, current.thread_id,
                request.state.owner_id, value.references)) if value.references is not None else snapshot["references"]
            media_catalog.validate_parameters(current.kind, model, parameters,
                generation_mode=generation_mode, references=references)
        except (KeyError, ValueError) as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        try:
            edited = await store.update_media_draft(draft_id, request.state.owner_id,
                model=value.model, generation_mode=value.generation_mode, parameters=value.parameters,
                reference_snapshots=references if value.references is not None else None)
            return {**edited.model_dump(mode="json"), "request_digest":media_draft_version(edited)}
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.post("/api/media/drafts/{draft_id}/confirm")
    async def confirm_media_draft(draft_id: str, request: Request):
        current = await store.get_media_draft(draft_id, request.state.owner_id)
        if not current: raise HTTPException(404, "Media draft not found")
        expected = confirmation_version(request)
        if expected != media_draft_version(current):
            raise HTTPException(409, "draft_digest_conflict")
        try:
            spec = media_catalog.resolve(current.kind, current.model)
            snapshot = await store.get_media_draft_snapshot(draft_id, request.state.owner_id)
            media_catalog.validate_parameters(current.kind, current.model, current.parameters,
                generation_mode=current.generation_mode, references=snapshot["references"])
            return await store.confirm_media_draft(draft_id, request.state.owner_id, provider_spec=spec, expected_digest=expected)
        except (KeyError, ValueError) as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.post("/api/turns/{turn_id}/media/drafts/confirm")
    async def confirm_media_batch(turn_id:str,request:Request):
        rows = await store.list_media_drafts_for_turn(turn_id, request.state.owner_id, with_references=True)
        drafts = [draft for draft, _ in rows]
        if not drafts:raise HTTPException(404,"Media batch not found")
        expected = confirmation_version(request)
        if expected != media_batch_version(turn_id, drafts):
            raise HTTPException(409, "draft_digest_conflict")
        specs={}
        try:
            for draft, references in rows:
                if draft.status!="awaiting_confirmation":continue
                spec=media_catalog.resolve(draft.kind,draft.model)
                media_catalog.validate_parameters(draft.kind,draft.model,draft.parameters,
                    generation_mode=draft.generation_mode,references=references)
                specs[draft.id]=spec
            for _ in range(20):
                batch=await store.media_batch_status(turn_id,request.state.owner_id)
                if not batch or batch["status"]!="open":break
                await asyncio.sleep(.25)
            return await store.confirm_media_batch(turn_id,request.state.owner_id,
                provider_specs=specs, expected_digest=expected)
        except (KeyError,ValueError) as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.post("/api/turns/{turn_id}/media/drafts/cancel")
    async def cancel_media_batch(turn_id:str,request:Request):
        try:return await store.cancel_media_batch(turn_id,request.state.owner_id)
        except KeyError:raise HTTPException(404,"Media batch not found")
        except RuntimeError as exc:raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.post("/api/media/drafts/{draft_id}/cancel")
    async def cancel_media_draft(draft_id: str, request: Request):
        try:
            return await store.cancel_media_draft(draft_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Media draft not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.get("/api/media/jobs/{job_id}")
    async def get_media_job(job_id: str, request: Request):
        value = await store.get_media_job(job_id, request.state.owner_id)
        if not value: raise HTTPException(404, "Media job not found")
        return value

    @app.get("/api/threads/{thread_id}/media/jobs")
    async def list_media_jobs(thread_id: str, request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        return await store.list_media_jobs(thread_id, request.state.owner_id)

    @app.post("/api/media/jobs/{job_id}/cancel")
    async def cancel_media_job(job_id: str, request: Request):
        try:
            return await store.request_media_cancel(job_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Media job not found")
        except RuntimeError as exc:
            if str(exc) == "media_cancel_not_supported":
                raise HTTPException(409, public_exception_code(exc,"request_conflict"))
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.post("/api/media/jobs/{job_id}/refresh")
    async def refresh_media_job(job_id: str, request: Request):
        try:
            value = await store.request_media_refresh(job_id, request.state.owner_id)
            event("media.job.refresh_requested", job_id=job_id, state=value.status,
                phase=value.phase)
            return value
        except KeyError:
            raise HTTPException(404, "Media job not found")

    @app.get("/api/threads/{thread_id}/sites/drafts")
    async def list_site_drafts(thread_id: str, request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        return await store.list_site_drafts(thread_id, request.state.owner_id)

    @app.post("/api/sites/drafts/{draft_id}/confirm")
    async def confirm_site_draft(draft_id: str, request: Request):
        try:
            return await store.confirm_site_draft(draft_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Site draft not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.post("/api/sites/drafts/{draft_id}/cancel")
    async def cancel_site_draft(draft_id: str, request: Request):
        try:
            return await store.cancel_site_draft(draft_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Site draft not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    async def site_draft_preview_response(draft_id: str, path: str, request: Request):
        try:
            path = safe_site_path(path.strip("/") or "index.html")
            file = await store.get_site_draft_file(draft_id, path, request.state.owner_id)
        except ValueError:
            file = None
        if file is None:
            raise HTTPException(404, "Site draft preview file not found")
        data = await asyncio.to_thread(objects.get, file["object_ref"], maximum=file["size"])
        if len(data) != file["size"] or hashlib.sha256(data).hexdigest() != file["sha256"]:
            raise HTTPException(409, "Site draft preview identity mismatch")
        headers = {"Cache-Control":"private, no-cache", "ETag":'"' + file["sha256"] + '"'}
        if file["mime"] == "text/html":
            data = isolated_site_html(data)
            headers["ETag"] = '"' + isolated_site_etag(file["sha256"]) + '"'
            headers["Content-Security-Policy"] = ("sandbox allow-scripts allow-forms allow-modals "
                "allow-pointer-lock allow-downloads; default-src 'self' data: blob:; "
                "script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                "media-src 'self' data: blob:; connect-src 'self'; worker-src 'self' blob:")
        return Response(data, media_type=file["mime"], headers=headers)

    @app.get("/api/sites/drafts/{draft_id}/preview/")
    async def site_draft_preview_index(draft_id: str, request: Request):
        return await site_draft_preview_response(draft_id, "index.html", request)

    @app.get("/api/sites/drafts/{draft_id}/preview/{path:path}")
    async def site_draft_preview_file(draft_id: str, path: str, request: Request):
        return await site_draft_preview_response(draft_id, path, request)

    @app.get("/api/threads/{thread_id}/sites/jobs")
    async def list_site_jobs(thread_id: str, request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        return await store.list_site_jobs(thread_id, request.state.owner_id)

    @app.get("/api/sites/jobs/{job_id}")
    async def get_site_job(job_id: str, request: Request):
        value = await store.get_site_job(job_id, request.state.owner_id)
        if not value:
            raise HTTPException(404, "Site deployment job not found")
        return value

    @app.post("/api/sites/jobs/{job_id}/retry")
    async def retry_site_job(job_id: str, request: Request):
        try:
            return await store.retry_site_job(job_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Site deployment job not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.get("/api/threads/{thread_id}/sites")
    async def list_site_projects(thread_id: str, request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        return await store.list_site_projects(thread_id, request.state.owner_id)

    @app.post("/api/sites/{project_id}/versions/{version_id}/activate")
    async def activate_site_version(project_id: str, version_id: str, request: Request):
        try:
            return await store.activate_site_version(project_id, version_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Site version not found")

    @app.post("/api/sites/{project_id}/unpublish")
    async def unpublish_site(project_id: str, request: Request):
        try:
            return await store.unpublish_site(project_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Site project not found")

    attachment_limits={"count":settings.max_attachment_count,"bytes":settings.max_attachment_bytes,
        "parallel":min(3,admission.limits["upload"])}

    def check_attachment_count(value):
        if len(value.attachments)>settings.max_attachment_count:
            raise HTTPException(422,"attachment_count_limit")

    @app.get("/api/session")
    async def session_ready(request: Request):
        account = request.state.account
        return {"ready": True, "ingress": request.state.ingress,"attachment_limits":attachment_limits,
            **({"reference_catalog":True,"reference_search_sources":references.switch.search_sources()}
               if reference_access(request) else {}),
            "authentication_required": request.state.ingress == "wj" and not account,
            "authenticated": bool(account),
            "user": account.model_dump(mode="json") if account else None}

    @app.post("/api/auth/login")
    async def login(value: LoginRequest, request: Request):
        source = request.headers.get("x-real-ip", "") if request.state.ingress == "wj" else ""
        source = source or (request.client.host if request.client else "unknown")
        try: canonical_username = normalize_username(value.username)
        except ValueError: canonical_username = "invalid-user"
        identity = hashlib.sha256((source + "\0" + canonical_username).encode()).hexdigest()
        ticket=await login_window.reserve(identity)
        if not ticket:raise HTTPException(429,"login_rate_limited")
        account = await account_auth.authenticate(value.username, value.password)
        if not account:
            raise HTTPException(401,"invalid_credentials")
        await login_window.success(identity,ticket)
        token, _ = await account_auth.create_session(account.id)
        response = JSONResponse({"authenticated":True,"user":account.model_dump(mode="json")})
        response.set_cookie(AUTH_COOKIE, token, httponly=True, samesite="lax", secure=secure_cookie(request),
            max_age=settings.auth_session_ttl_seconds, path=cookie_path(request))
        return response

    @app.post("/api/auth/register")
    async def register(value: RegisterRequest, request: Request):
        if request.state.ingress == "wj":
            raise HTTPException(403, "registration_not_available")
        if request.state.account:
            raise HTTPException(409, "already_authenticated")
        try:
            username = writable_username(value.username)
            password_hash = await account_auth.hash_password(value.password)
            operation_id = await store.accounts.registration_attempt(request.state.owner_id, username)
            try:
                existing = await store.accounts.registration_result(
                    operation_id, request.state.owner_id)
            except KeyError:
                existing = None
            if existing:
                if existing["state"] == "pending":
                    await store.drive_lifecycle(operation_id)
                    existing = await store.accounts.registration_result(
                        operation_id, request.state.owner_id)
                if existing["state"] == "refused":
                    raise RuntimeError(existing["error_code"])
                if existing["state"] == "pending":
                    return JSONResponse({"operation_id":operation_id,"state":"pending"},
                        status_code=202)
                replay = await store.accounts.registration_replay_user(
                    request.state.owner_id, username)
                account = await account_auth.authenticate(value.username, value.password)
                if not replay or not account or account.id != replay.id:
                    raise RuntimeError("registration_identity_conflict")
                token, _ = await account_auth.create_session(account.id)
            else:
                token, digest, expires_at = account_auth.new_session()
                result = await store.begin_registration(operation_id, request.state.owner_id,
                    username, password_hash, session_token_hash=digest,
                    session_expires_at=expires_at)
                if result["state"] == "refused":
                    raise RuntimeError(result["error_code"])
                if result["state"] == "pending":
                    response = JSONResponse({"operation_id":operation_id,"state":"pending"},
                        status_code=202)
                    response.set_cookie(AUTH_COOKIE, token, httponly=True, samesite="lax",
                        secure=secure_cookie(request), max_age=settings.auth_session_ttl_seconds,
                        path=cookie_path(request))
                    return response
                account = await store.accounts.get_user(result["user_id"])
                if account is None:
                    raise RuntimeError("registration_result_invalid")
            if (workspace_policy and workspace_policy.provisioning.registration_trigger):
                try:
                    await store.ensure_persistent_workspace(account.owner_id,workspace_policy,
                        authenticated=True)
                except Exception as exc:
                    event('persistent_workspace.registration_ensure_failed',level=logging.WARNING,
                        provider=workspace_policy.provider,exc=exc)
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))
        response = JSONResponse({"authenticated": True, "user": account.model_dump(mode="json")})
        response.delete_cookie(COOKIE, path=cookie_path(request))
        response.set_cookie(AUTH_COOKIE, token, httponly=True, samesite="lax", secure=secure_cookie(request),
            max_age=settings.auth_session_ttl_seconds, path=cookie_path(request))
        return response

    @app.get("/api/auth/registrations/{operation_id}")
    async def registration_status(operation_id: str, request: Request):
        try:
            result = await store.accounts.registration_result(operation_id, request.state.owner_id)
            if result["state"] == "pending":
                await store.drive_lifecycle(operation_id)
                result = await store.accounts.registration_result(operation_id, request.state.owner_id)
            return result
        except KeyError:
            raise HTTPException(404, "registration_not_found")

    @app.post("/api/auth/logout")
    async def logout(request: Request):
        if request.state.auth_token_hash:await store.delete_auth_session(request.state.auth_token_hash)
        response = JSONResponse({"authenticated":False})
        response.delete_cookie(AUTH_COOKIE,path=cookie_path(request))
        return response

    @app.post("/api/auth/change-username")
    async def change_username(value: ChangeUsernameRequest, request: Request):
        if request.state.ingress == "wj":
            raise HTTPException(403, "account_action_not_available")
        account = request.state.account
        if not account:raise HTTPException(401,"authentication_required")
        if not await account_auth.verify_account(account,value.current_password):
            raise HTTPException(401,"current_password_incorrect")
        username = writable_username(value.username)
        try:updated = await store.update_username(account.id,username)
        except RuntimeError as exc:raise HTTPException(409, public_exception_code(exc,"request_conflict"))
        return {"authenticated":True,"user":updated.model_dump(mode="json")}

    @app.post("/api/auth/change-password")
    async def change_password(value: ChangePasswordRequest, request: Request):
        account = request.state.account
        if not account:raise HTTPException(401,"authentication_required")
        if not await account_auth.verify_account(account,value.current_password):
            raise HTTPException(401,"current_password_incorrect")
        try:password_hash = await account_auth.hash_password(value.new_password)
        except ValueError as exc:raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        await store.update_password(account.id,password_hash,keep_token_hash=request.state.auth_token_hash)
        return {"changed":True}

    @app.post("/api/auth/profile")
    async def update_profile(value: UpdateAccountRequest, request: Request):
        account = request.state.account
        if not account: raise HTTPException(401, "authentication_required")
        if request.state.ingress == "wj" and value.username is not None:
            raise HTTPException(403, "account_action_not_available")
        if not await account_auth.verify_account(account, value.current_password):
            raise HTTPException(401, "current_password_incorrect")
        try:
            username = writable_username(value.username) if value.username is not None else None
            password_hash = await account_auth.hash_password(value.new_password) if value.new_password else None
            updated = await store.update_account(account.id, username=username, password_hash=password_hash,
                keep_token_hash=request.state.auth_token_hash)
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))
        return {"authenticated": True, "user": updated.model_dump(mode="json")}

    @app.get("/api/auth/turn-priority")
    async def get_turn_priority(request: Request):
        account = request.state.account
        if not account:
            raise HTTPException(401, "authentication_required")
        priority = await store.get_owner_turn_priority(account.owner_id)
        return {"priority": min(priority, settings.turn_priority_levels),
                "max_priority": settings.turn_priority_levels}

    @app.put("/api/auth/turn-priority")
    async def set_turn_priority(value: TurnPriorityUpdate, request: Request):
        account = request.state.account
        if not account:
            raise HTTPException(401, "authentication_required")
        if value.priority > settings.turn_priority_levels:
            raise HTTPException(422, "turn_priority_invalid")
        await store.set_owner_turn_priority(account.owner_id, value.priority)
        return {"priority": value.priority, "max_priority": settings.turn_priority_levels}

    def private_skill_owner(request:Request):
        account=request.state.account
        if not account:raise HTTPException(401,"authentication_required")
        return account.owner_id

    async def store_skill_files(skill_id,owner_id,rows):
        current=await store.core.list_user_skill_draft_files(skill_id,owner_id)
        if len({row["path"] for row in current}|{path for path,_,_ in rows})>settings.user_skill_max_files:
            raise HTTPException(409,"user_skill_file_count_limit")
        values=[]
        for path,data,mime in rows:
            digest=hashlib.sha256(data).hexdigest()
            object_ref,stored=await asyncio.to_thread(objects.put,data)
            if stored!=digest:raise RuntimeError("user_skill_object_digest_mismatch")
            values.append((path,{"object_ref":object_ref,"sha256":digest,
                "size":len(data),"mime":mime}))
        await store.core.put_user_skill_draft_files(skill_id,owner_id,values)

    @app.get("/api/user-skills")
    async def list_private_skills(request:Request,include_deleted:bool=False):
        return {"items":await store.core.list_user_skills(
            private_skill_owner(request),include_deleted=include_deleted)}

    @app.post("/api/artifacts/{artifact_id}/install-user-skill",status_code=201)
    async def install_private_skill_artifact(artifact_id:str,request:Request):
        owner_id=private_skill_owner(request)
        artifact=await store.get_artifact_for_owner(artifact_id,owner_id)
        if not artifact or not artifact.path.lower().endswith(".skill.zip"):
            raise HTTPException(404,"user_skill_package_not_found")
        if artifact.size>settings.user_skill_max_archive_bytes:
            raise HTTPException(409,"user_skill_archive_too_large")
        data=await asyncio.to_thread(objects.get,artifact.object_ref,
            maximum=settings.user_skill_max_archive_bytes)
        async with user_skill_imports:
            try:rows=await asyncio.to_thread(unpack_user_skill,data,PurePosixPath(artifact.path).name,
                max_archive_bytes=settings.user_skill_max_archive_bytes,
                max_file_bytes=settings.user_skill_max_file_bytes,
                max_unpacked_bytes=settings.user_skill_max_unpacked_bytes,
                max_files=settings.user_skill_max_files)
            except (ValueError,SyntaxError) as exc:raise HTTPException(422,
                public_exception_code(exc,"user_skill_import_invalid")) from exc
        entry=next((content for path,content,_ in rows if path=="SKILL.md"),None)
        if entry is None:raise HTTPException(422,"user_skill_entry_missing")
        try:metadata=validate_user_skill_entry(entry)
        except ValueError as exc:raise HTTPException(422,
            public_exception_code(exc,"user_skill_publish_invalid")) from exc
        values=[]
        for path,content,mime in rows:
            object_ref,digest=await asyncio.to_thread(objects.put,content)
            values.append((path,{"object_ref":object_ref,"sha256":digest,
                "size":len(content),"mime":mime}))
        existing=await store.core.list_user_skills(owner_id)
        default_enabled=sum(row["default_enabled"] and row["state"]=="ACTIVE"
            for row in existing)<settings.user_skill_max_turn_count
        try:return await store.core.install_user_skill(owner_id,metadata["name"],metadata["name"],
            metadata["description"],values,max_count=settings.user_skill_max_count,
            max_versions=settings.user_skill_max_versions,
            default_enabled=default_enabled)
        except RuntimeError as exc:raise HTTPException(409,
            public_exception_code(exc,"user_skill_install_conflict")) from exc
        except ValueError as exc:raise HTTPException(422,
            public_exception_code(exc,"user_skill_install_invalid")) from exc

    @app.post("/api/user-skills",status_code=201)
    async def create_private_skill(value:UserSkillCreate,request:Request):
        owner_id=private_skill_owner(request)
        existing=await store.core.list_user_skills(owner_id,include_deleted=False)
        if len(existing)>=settings.user_skill_max_count:
            raise HTTPException(409,"user_skill_count_limit")
        content=("---\nname: "+value.slug+"\ndescription: "+value.description.replace("\n"," ")+
            "\n---\n\n# "+value.name+"\n\n请描述何时使用此 Skill、执行步骤和验收标准。\n").encode()
        object_ref,digest=await asyncio.to_thread(objects.put,content)
        try:created=await store.core.create_user_skill(owner_id,value.slug,value.name,
            value.description,{"object_ref":object_ref,"sha256":digest,"size":len(content),
                "mime":"text/markdown"})
        except RuntimeError as exc:raise HTTPException(409,public_exception_code(exc,"request_conflict")) from exc
        if sum(row["default_enabled"] and row["state"]=="ACTIVE"
                for row in existing)>=settings.user_skill_max_turn_count:
            await store.core.update_user_skill(created["id"],owner_id,default_enabled=False)
            created=await store.core.get_user_skill(created["id"],owner_id)
        return created

    @app.get("/api/user-skills/{skill_id}")
    async def get_private_skill(skill_id:str,request:Request):
        value=await store.core.get_user_skill(skill_id,private_skill_owner(request),include_deleted=True)
        if not value:raise HTTPException(404,"user_skill_not_found")
        return value

    @app.patch("/api/user-skills/{skill_id}")
    async def update_private_skill(skill_id:str,value:UserSkillUpdate,request:Request):
        owner_id=private_skill_owner(request)
        if value.default_enabled:
            enabled=sum(row["default_enabled"] and row["state"]=="ACTIVE" and row["id"]!=skill_id
                for row in await store.core.list_user_skills(owner_id))
            if enabled>=settings.user_skill_max_turn_count:
                raise HTTPException(409,"user_skill_turn_count_limit")
        try:await store.core.update_user_skill(skill_id,owner_id,**value.model_dump())
        except KeyError as exc:raise HTTPException(404,"user_skill_not_found") from exc
        return await store.core.get_user_skill(skill_id,owner_id)

    @app.post("/api/user-skills/{skill_id}/draft")
    async def edit_private_skill(skill_id:str,request:Request):
        owner_id=private_skill_owner(request)
        try:draft_id=await store.core.ensure_user_skill_draft(skill_id,owner_id)
        except KeyError as exc:raise HTTPException(404,"user_skill_not_found") from exc
        return {"draft_id":draft_id,
            "files":await store.core.list_user_skill_draft_files(skill_id,owner_id)}

    @app.get("/api/user-skills/{skill_id}/draft/files")
    async def list_private_skill_files(skill_id:str,request:Request):
        try:return {"items":await store.core.list_user_skill_draft_files(
            skill_id,private_skill_owner(request))}
        except KeyError as exc:raise HTTPException(404,"user_skill_draft_not_found") from exc

    @app.put("/api/user-skills/{skill_id}/draft/files/{path:path}")
    async def put_private_skill_file(skill_id:str,path:str,request:Request,
                                     mime:str="application/octet-stream"):
        owner_id=private_skill_owner(request)
        data=await limited_body(request,settings.user_skill_max_file_bytes)
        try:mime=validate_user_skill_file(path,data,settings.user_skill_max_file_bytes)
        except (ValueError,SyntaxError) as exc:raise HTTPException(422,
            public_exception_code(exc,"user_skill_file_invalid")) from exc
        object_ref,digest=await asyncio.to_thread(objects.put,data)
        current=await store.core.list_user_skill_draft_files(skill_id,owner_id)
        if path not in {row["path"] for row in current} and len(current)>=settings.user_skill_max_files:
            raise HTTPException(409,"user_skill_file_count_limit")
        try:await store.core.put_user_skill_draft_file(skill_id,owner_id,path,
            {"object_ref":object_ref,"sha256":digest,"size":len(data),"mime":mime})
        except KeyError as exc:raise HTTPException(404,"user_skill_draft_not_found") from exc
        except ValueError as exc:raise HTTPException(422,
            public_exception_code(exc,"user_skill_file_invalid")) from exc
        return {"path":path,"sha256":digest,"size":len(data),"mime":mime}

    @app.get("/api/user-skills/{skill_id}/draft/files/{path:path}")
    async def get_private_skill_file(skill_id:str,path:str,request:Request):
        value=await store.core.get_user_skill_draft_file(skill_id,private_skill_owner(request),path)
        if not value:raise HTTPException(404,"user_skill_file_not_found")
        return await immutable_object_response(SimpleNamespace(**value),maximum=settings.user_skill_max_file_bytes,
            request=request,filename=PurePosixPath(path).name,inline=True)

    @app.delete("/api/user-skills/{skill_id}/draft/files/{path:path}",status_code=204)
    async def delete_private_skill_file(skill_id:str,path:str,request:Request):
        try:await store.core.delete_user_skill_draft_file(
            skill_id,private_skill_owner(request),path)
        except KeyError as exc:raise HTTPException(404,"user_skill_file_not_found") from exc
        return Response(status_code=204)

    @app.post("/api/user-skills/{skill_id}/draft/import",status_code=202)
    async def import_private_skill_archive(skill_id:str,request:Request,filename:str="skill.zip"):
        owner_id=private_skill_owner(request);data=await limited_body(
            request,settings.user_skill_max_archive_bytes)
        async with user_skill_imports:
            try:rows=await asyncio.to_thread(unpack_user_skill,data,filename,
                max_archive_bytes=settings.user_skill_max_archive_bytes,
                max_file_bytes=settings.user_skill_max_file_bytes,
                max_unpacked_bytes=settings.user_skill_max_unpacked_bytes,
                max_files=settings.user_skill_max_files)
            except (ValueError,SyntaxError) as exc:raise HTTPException(422,
                public_exception_code(exc,"user_skill_import_invalid")) from exc
            try:await store_skill_files(skill_id,owner_id,rows)
            except KeyError as exc:raise HTTPException(404,"user_skill_draft_not_found") from exc
            except ValueError as exc:raise HTTPException(422,
                public_exception_code(exc,"user_skill_import_invalid")) from exc
        return {"imported":len(rows),"files":await store.core.list_user_skill_draft_files(
            skill_id,owner_id)}

    @app.post("/api/user-skills/{skill_id}/draft/import-url",status_code=202)
    async def import_private_skill_url(skill_id:str,value:UserSkillUrlImport,request:Request):
        owner_id=private_skill_owner(request)
        try:operation_id=await store.core.create_user_skill_url_import(
            skill_id,owner_id,value.url)
        except KeyError as exc:raise HTTPException(404,"user_skill_draft_not_found") from exc
        except RuntimeError as exc:raise HTTPException(409,
            public_exception_code(exc,"user_skill_import_conflict")) from exc
        return {"operation_id":operation_id,"state":"PENDING"}

    @app.get("/api/user-skill-operations/{operation_id}")
    async def private_skill_operation(operation_id:str,request:Request):
        value=await store.core.get_user_skill_operation(operation_id,private_skill_owner(request))
        if not value:raise HTTPException(404,"user_skill_operation_not_found")
        return value

    @app.post("/api/user-skills/{skill_id}/publish")
    async def publish_private_skill(skill_id:str,request:Request):
        owner_id=private_skill_owner(request)
        files=await store.core.list_user_skill_draft_files(skill_id,owner_id,include_object_refs=True)
        if len(files)>settings.user_skill_max_files or sum(row["size"] for row in files)>settings.user_skill_max_unpacked_bytes:
            raise HTTPException(409,"user_skill_size_limit")
        versions=await store.core.list_user_skill_versions(skill_id,owner_id)
        if len(versions)>=settings.user_skill_max_versions:raise HTTPException(
            409,"user_skill_version_limit")
        entry=next((row for row in files if row["path"]=="SKILL.md"),None)
        if not entry:raise HTTPException(422,"user_skill_entry_missing")
        try:
            data=await asyncio.to_thread(objects.get,entry["object_ref"],
                maximum=min(settings.user_skill_max_file_bytes,1024*1024))
            validate_user_skill_entry(data)
        except (ValueError,KeyError) as exc:raise HTTPException(422,
            public_exception_code(exc,"user_skill_publish_invalid")) from exc
        try:return await store.core.publish_user_skill(skill_id,owner_id)
        except (KeyError,ValueError) as exc:raise HTTPException(
            404 if isinstance(exc,KeyError) else 422,public_exception_code(exc,"user_skill_publish_invalid")) from exc

    @app.get("/api/user-skills/{skill_id}/versions")
    async def list_private_skill_versions(skill_id:str,request:Request):
        try:return {"items":await store.core.list_user_skill_versions(
            skill_id,private_skill_owner(request))}
        except KeyError as exc:raise HTTPException(404,"user_skill_not_found") from exc

    @app.post("/api/user-skills/{skill_id}/versions/{version_id}/activate")
    async def activate_private_skill_version(skill_id:str,version_id:str,request:Request):
        owner_id=private_skill_owner(request)
        try:await store.core.activate_user_skill_version(skill_id,version_id,owner_id)
        except KeyError as exc:raise HTTPException(404,"user_skill_version_not_found") from exc
        return await store.core.get_user_skill(skill_id,owner_id)

    @app.delete("/api/user-skills/{skill_id}",status_code=202)
    async def delete_private_skill(skill_id:str,request:Request):
        try:await store.core.delete_user_skill(skill_id,private_skill_owner(request))
        except KeyError as exc:raise HTTPException(404,"user_skill_not_found") from exc
        return {"deleted":True,"recoverable":True}

    @app.post("/api/user-skills/{skill_id}/disable")
    async def disable_private_skill(skill_id:str,request:Request):
        owner_id=private_skill_owner(request)
        try:await store.core.set_user_skill_enabled(skill_id,owner_id,False)
        except KeyError as exc:raise HTTPException(404,"user_skill_not_found") from exc
        return await store.core.get_user_skill(skill_id,owner_id)

    @app.post("/api/user-skills/{skill_id}/enable")
    async def enable_private_skill(skill_id:str,request:Request):
        owner_id=private_skill_owner(request)
        current=await store.core.get_user_skill(skill_id,owner_id)
        if not current:raise HTTPException(404,"user_skill_not_found")
        if current["default_enabled"]:
            enabled=sum(row["default_enabled"] and row["state"]=="ACTIVE"
                for row in await store.core.list_user_skills(owner_id) if row["id"]!=skill_id)
            if enabled>=settings.user_skill_max_turn_count:
                raise HTTPException(409,"user_skill_turn_count_limit")
        try:await store.core.set_user_skill_enabled(skill_id,owner_id,True)
        except KeyError as exc:raise HTTPException(404,"user_skill_not_found") from exc
        return await store.core.get_user_skill(skill_id,owner_id)

    @app.post("/api/user-skills/{skill_id}/restore")
    async def restore_private_skill(skill_id:str,request:Request):
        owner_id=private_skill_owner(request)
        try:await store.core.restore_user_skill(skill_id,owner_id)
        except KeyError as exc:raise HTTPException(404,"user_skill_not_found") from exc
        return await store.core.get_user_skill(skill_id,owner_id)

    @app.get("/api/auth/avatar")
    async def get_avatar(request: Request):
        account = request.state.account
        if not account: raise HTTPException(401, "authentication_required")
        value = await store.get_user_avatar(account.id)
        if not value: raise HTTPException(404, "avatar_not_found")
        object_ref, mime = value
        data = await asyncio.to_thread(objects.get, object_ref, maximum=MAX_AVATAR_BYTES)
        return Response(data, media_type=mime, headers={"Cache-Control":"private, no-store",
            "Content-Security-Policy":"sandbox; default-src 'none'"})

    @app.post("/api/auth/avatar")
    async def set_avatar(request: Request):
        account = request.state.account
        if not account: raise HTTPException(401, "authentication_required")
        if request.state.ingress == "wj": raise HTTPException(403, "account_action_not_available")
        data = await limited_body(request, MAX_AVATAR_BYTES)
        try: mime = avatar_mime(data)
        except ValueError as exc: raise HTTPException(422, "invalid_avatar_format") from exc
        object_ref, _ = await asyncio.to_thread(objects.put, data)
        updated = await store.set_user_avatar(account.id, object_ref, mime)
        return {"authenticated": True, "user": updated.model_dump(mode="json")}

    @app.delete("/api/auth/avatar")
    async def delete_avatar(request: Request):
        account = request.state.account
        if not account: raise HTTPException(401, "authentication_required")
        if request.state.ingress == "wj": raise HTTPException(403, "account_action_not_available")
        updated = await store.set_user_avatar(account.id)
        return {"authenticated": True, "user": updated.model_dump(mode="json")}

    @app.post("/api/threads")
    async def create_thread(value: ThreadCreate, request: Request):
        try:
            resolved = catalog.resolve(value.harness, value.model, value.reasoning_level)
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        return await store.create_thread(value, resolved, request.state.owner_id)

    @app.get("/api/threads")
    async def list_threads(request: Request, archived: bool = False):
        return await store.list_thread_summaries(request.state.owner_id, archived=archived)

    @app.get("/api/threads/{thread_id}")
    async def get_thread(thread_id: str, request: Request):
        value = await store.get_visible_thread(thread_id, request.state.owner_id)
        if not value:
            raise HTTPException(404, "Thread not found")
        return value

    @app.post("/api/threads/{thread_id}/read")
    async def mark_thread_read(thread_id: str, value: ThreadRead, request: Request):
        try:
            turn_id = await store.mark_thread_read(thread_id, value.turn_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Thread not found")
        return {"read_turn_id": turn_id}

    @app.post("/api/threads/{thread_id}/archive")
    async def archive_thread(thread_id: str, request: Request):
        try:
            result = await broker.set_thread_archived(thread_id, request.state.owner_id, archived=True)
            if getattr(result, "state", "") == "pending":
                return JSONResponse({"operation_id":result.operation_id,"state":"pending"},
                    status_code=202)
            return result
        except KeyError:
            raise HTTPException(404, "Thread not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.post("/api/threads/{thread_id}/unarchive")
    async def unarchive_thread(thread_id: str, request: Request):
        try:
            result = await broker.set_thread_archived(thread_id, request.state.owner_id, archived=False)
            if getattr(result, "state", "") == "pending":
                return JSONResponse({"operation_id":result.operation_id,"state":"pending"},
                    status_code=202)
            return result
        except KeyError:
            raise HTTPException(404, "Thread not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.delete("/api/threads/{thread_id}")
    async def delete_thread(thread_id: str, request: Request):
        owner_id = request.state.owner_id

        async def accepted_delete():
            deletions = await store.committing_thread_deletions(owner_id, thread_id=thread_id)
            if operation_id := deletions.get(thread_id):
                return JSONResponse({"operation_id": operation_id, "state": "pending",
                    "deletion_committed": True}, status_code=202)

        if response := await accepted_delete():
            return response
        try:
            result = await broker.delete_thread(thread_id, owner_id)
        except KeyError:
            raise HTTPException(404, "Thread not found")
        except RuntimeError as exc:
            if str(exc) == "lifecycle_admission_blocked":
                if response := await accepted_delete():
                    return response
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))
        if result.state == "pending":
            if response := await accepted_delete():
                return response
            return JSONResponse({"operation_id":result.operation_id,"state":"pending"},
                status_code=202)
        return Response(status_code=204)

    @app.get("/api/lifecycle/{operation_id}")
    async def lifecycle_status(operation_id: str, request: Request):
        try:
            result = await store.lifecycle_status(operation_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "lifecycle_operation_not_found")
        payload = {"operation_id": result.operation_id, "state": result.state, "error_code": result.error_code}
        if result.state == "pending" and await store.committing_thread_deletions(
                request.state.owner_id, operation_id=operation_id):
            payload["deletion_committed"] = True
        return payload

    @app.post("/api/threads/{thread_id}/turns")
    async def create_turn(thread_id: str, value: ChatTurnCreate, request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        check_attachment_count(value)
        if not await store.attachments_owned(request.state.owner_id, value.attachments):
            raise HTTPException(404, "Attachment not found")
        try:
            network_access = "public" if request.state.account else "restricted"
            result = await broker.submit(thread_id, value, network_access=network_access,
                account_owner=account_owner(request), browser_owner=getattr(request.state, "browser_owner_id", ""))
            request.state.log_context.update({"thread_id":thread_id,"turn_id":result.id})
            return result
        except KeyError:
            raise HTTPException(404, "Thread not found")
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.get("/api/threads/{thread_id}/turns")
    async def list_turns(thread_id: str, request: Request, overview: bool = False, limit: int = 121,
                         window:int=0, before_turn:str=""):
        owner = request.state.owner_id
        thread = await store.get_visible_thread(thread_id, owner)
        if not thread:
            raise HTTPException(404, "Thread not found")
        if window<0 or window>240 or (before_turn and (not window or overview)):
            raise HTTPException(422,"invalid_turn_window")
        async def page():
            try:
                rows,cursor=await store.turn_window(thread_id,owner,window,before=before_turn)
            except KeyError:
                raise HTTPException(404,"Turn cursor not found") from None
            if overview and thread.active_turn_id and all(t.id!=thread.active_turn_id for t in rows):
                current=await store.get_turn_for_owner(thread.active_turn_id,owner)
                if current and current.thread_id==thread_id:
                    rows.insert(0,current)
            return await store.project_turn_stages(thread_id,owner,turns=rows),cursor
        if not overview:
            if not window:
                return await store.project_turn_stages(thread_id, owner)
            values,cursor=await page()
            return {"turns":values,"next_before":cursor}
        # Sample the committed sequence before either read. An event concurrent
        # with the snapshot can be seen twice but must never be skipped.
        active = thread.active_turn_id
        after = await store.event_high_water(active) if active else 0
        # Read items last. If the Turn just reached a terminal state, the
        # client will not open SSE and must already have its final transcript.
        if window:
            turns,cursor=await page()
        else:
            turns,cursor=await store.project_turn_stages(thread_id,owner),None
        items = await store.items_after(thread_id,0,min(240,max(1,limit)),owner,latest=True,compact=True)
        return {"turns":turns,**({"next_before":cursor} if window else {}),"page":transcript_delta(items, request.headers.get("X-Transcript-Base","")),
                "resume":{"turn_id":active,"after":after} if active else None}

    @app.get("/api/threads/{thread_id}/workspace/{section}")
    async def workspace_section(thread_id: str, section: str, request: Request):
        owner = request.state.owner_id
        if section not in {"controls","panels"} or not await store.get_visible_thread(thread_id,owner):
            raise HTTPException(404,"Thread not found")
        if section == "controls":
            reads = {
                "interactions":store.list_interactions(thread_id,owner),
                "pause":thread_pause_status(thread_id,request),
                "files":store.current_project_files(thread_id,owner),
            }
        else:
            reads = {
                "groups":_list_job_group_drafts(thread_id,request),
                "waits":execution_graph.waits(thread_id,owner),
                "mediaDrafts":_list_media_drafts(thread_id,request),
                "mediaJobs":store.list_media_jobs(thread_id,owner),
                "siteDrafts":store.list_site_drafts(thread_id,owner),
                "siteJobs":store.list_site_jobs(thread_id,owner),
                "sites":store.list_site_projects(thread_id,owner),
            }
        # Each repository owns its session. Keep partial errors distinct from
        # successful empty lists and never serialize exceptions to the client.
        values = await asyncio.gather(*reads.values(),return_exceptions=True)
        result = {}
        for key,value in zip(reads,values,strict=True):
            if isinstance(value,asyncio.CancelledError):
                raise value
            if isinstance(value,Exception):
                event("workspace.section.failed",level=logging.WARNING,exc=value,
                      thread_id=thread_id,operation=key)
            else:
                result[key] = value
        return result

    @app.get("/api/threads/{thread_id}/items")
    async def list_items(thread_id: str, request: Request, after: int = 0, limit: int = 200,
                         latest: bool = False, before: int | None = None, compact: bool = False):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        items = await store.items_after(thread_id, after, min(max(limit, 1), 500), request.state.owner_id,
            latest=latest, before=before, compact=compact)
        if latest and compact and request.headers.get("X-Transcript-Delta") == "1" and limit <= 240:
            return transcript_delta(items, request.headers.get("X-Transcript-Base", ""))
        return items

    @app.get("/api/threads/{thread_id}/execution-graph")
    async def thread_execution_graph(thread_id: str, request: Request, cursor: str = "",
                                     include_history: bool = False, history_before: str = ""):
        try:
            return await execution_graph.snapshot(thread_id, request.state.owner_id,
                cursor=cursor, include_history=include_history,history_before=history_before)
        except KeyError:
            raise HTTPException(404, "Thread not found")

    @app.get("/api/threads/{thread_id}/job-waits")
    async def thread_job_waits(thread_id: str, request: Request):
        try:
            return await execution_graph.waits(thread_id,request.state.owner_id)
        except KeyError:
            raise HTTPException(404,"Thread not found")

    @app.get("/api/jobs/{job_id}/activities")
    async def job_activities(job_id: str, request: Request, after: int = 0, limit: int = 500,
                             view: str = "display"):
        job = await store.get_job_for_owner(job_id, request.state.owner_id)
        if not job:
            raise HTTPException(404, "Job not found")
        if view=="raw":return await store.list_job_activities(job_id,after,limit)
        if view!="display":raise HTTPException(422,"Invalid activity view")
        return await store.list_job_display_activities(job_id,after,limit)

    @app.get("/api/threads/{thread_id}/project-files")
    async def list_project_files(thread_id: str, request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        return await store.current_project_files(thread_id, request.state.owner_id)

    async def ensure_project_files_mutable(thread_id: str, owner_id: str) -> None:
        if await store.get_sandbox_control(thread_id, owner_id):
            raise HTTPException(409, "sandbox_takeover_active")

    @app.post("/api/threads/{thread_id}/project-files")
    async def upload_project_file(thread_id: str, request: Request, path: str, mime: str = "application/octet-stream"):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        await ensure_project_files_mutable(thread_id, request.state.owner_id)
        try:
            path = managed_project_path(path, upload=True)
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        data = await limited_body(request, settings.max_attachment_bytes)
        mime = MimeRegistry.iso_image_mime(data) or mime
        object_ref, digest = await asyncio.to_thread(objects.put, data)
        value, _ = await store.register_project_file(thread_id, path=path, source_type="upload",
            source_turn_id="", sha256=digest, size=len(data), mime=mime, object_ref=object_ref)
        return value

    @app.get("/api/threads/{thread_id}/project-files/history")
    async def project_file_history(thread_id: str, path: str, request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        try:
            path = managed_project_path(path)
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        return await store.project_file_history(thread_id, path, request.state.owner_id)

    @app.get("/api/threads/{thread_id}/interactions")
    async def list_interactions(thread_id: str, request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        return await store.list_interactions(thread_id, request.state.owner_id)

    @app.post("/api/interactions/{interaction_id}/respond")
    async def respond_interaction(interaction_id: str, value: InteractionResponse, request: Request):
        try:
            return await broker.respond_interaction(interaction_id, request.state.owner_id, value)
        except KeyError as exc:
            raise HTTPException(404,"user_skill_not_found" if str(exc).strip("'")=="user_skill_not_found"
                else "Interaction not found") from exc
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.get("/api/turns/{turn_id}")
    async def get_turn(turn_id: str, request: Request):
        value = await store.get_turn_for_owner(turn_id, request.state.owner_id)
        if not value:
            raise HTTPException(404, "Turn not found")
        projected,=await store.project_turn_stages(value.thread_id,request.state.owner_id,turns=[value])
        return {**projected.model_dump(mode="json"), "artifacts": [item.model_dump(mode="json") for item in await store.artifacts(turn_id)]}

    @app.get("/api/turns/{turn_id}/project-files")
    async def turn_project_files(turn_id: str, request: Request):
        if not await store.get_turn_for_owner(turn_id, request.state.owner_id):
            raise HTTPException(404, "Turn not found")
        return await store.turn_project_files(turn_id, request.state.owner_id)

    @app.post("/api/turns/{turn_id}/cancel")
    async def cancel_turn(turn_id: str, request: Request):
        if not await store.get_turn_for_owner(turn_id, request.state.owner_id):
            raise HTTPException(404, "Turn not found")
        try:
            await broker.cancel(turn_id)
        except KeyError:
            raise HTTPException(404, "Turn not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))
        return {"accepted": True}

    @app.get("/api/threads/{thread_id}/pause")
    async def thread_pause_status(thread_id: str, request: Request):
        try:
            control = await store.get_thread_control(thread_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Thread not found")
        participants = await store.list_pause_participants(thread_id, control.generation)
        return {**control.model_dump(mode="json"),
            "participants": [value.model_dump(mode="json") for value in participants]}

    @app.post("/api/threads/{thread_id}/pause")
    async def pause_thread_work(thread_id: str, request: Request):
        try:
            control = await broker.pause_thread(thread_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Thread not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))
        participants = await store.list_pause_participants(thread_id, control.generation)
        return {**control.model_dump(mode="json"),
            "participants": [value.model_dump(mode="json") for value in participants]}

    @app.post("/api/threads/{thread_id}/resume")
    async def resume_thread_work(thread_id: str, request: Request):
        try:
            return await store.resume_thread(thread_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Thread not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    async def cancel_active_turn(turn_id: str):
        try:
            await broker.cancel(turn_id)
        except RuntimeError as exc:
            # Completion can win between the active snapshot and cancellation.
            if str(exc) != "turn_already_terminal":
                raise HTTPException(409, "turn_cancel_unconfirmed") from exc

    @app.post("/api/threads/{thread_id}/stop-all")
    async def stop_all_thread_work(thread_id: str, request: Request):
        thread = await store.get_visible_thread(thread_id, request.state.owner_id)
        if not thread:
            raise HTTPException(404, "Thread not found")
        jobs = await store.stop_all_jobs(thread_id, request.state.owner_id)
        if thread.active_turn_id:
            active = await store.get_turn(thread.active_turn_id)
            if active and active.state not in TERMINAL:
                await cancel_active_turn(active.id)
        return {"accepted": True, "jobs": jobs}

    @app.post("/api/turns/{turn_id}/inputs")
    async def append_turn_input(turn_id: str, value: ChatTurnInputCreate, request: Request):
        turn = await store.get_turn_for_owner(turn_id, request.state.owner_id)
        if not turn:
            raise HTTPException(404, "Turn not found")
        check_attachment_count(value)
        if not await store.attachments_owned(request.state.owner_id, value.attachments):
            raise HTTPException(404, "Attachment not found")
        if sum(item.size for item in value.attachments) > settings.max_attachment_bytes:
            raise HTTPException(413, "Attachments exceed the input byte limit")
        try:
            result, created = await store.create_turn_input(turn_id, value, request.state.owner_id)
            request.state.log_context.update({"turn_id":turn_id,"thread_id":turn.thread_id,"input_id":result.id})
            event("input.accepted",turn_id=turn_id,thread_id=turn.thread_id,input_id=result.id,reused=not created)
            if created:
                try:
                    await broker.try_deliver_input(result)
                except httpx.TransportError:
                    # The Runtime may have accepted the input before the reply
                    # was lost. Do not retry it as a fresh execution.
                    await store.set_input_status(result.id, "unknown", "delivery_unconfirmed",
                        execution_id=turn.runtime_execution_id)
                    event("input.delivery.unknown",level=logging.WARNING,turn_id=turn_id,input_id=result.id)
                except Exception as exc:
                    await store.set_input_status(result.id, "failed", "delivery_failed",
                        execution_id=turn.runtime_execution_id)
                    raise HTTPException(409, "input_delivery_failed") from exc
            return await store.get_turn_input(result.id)
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.get("/api/turns/{turn_id}/inputs")
    async def list_turn_inputs(turn_id: str, request: Request):
        if not await store.get_turn_for_owner(turn_id, request.state.owner_id):
            raise HTTPException(404, "Turn not found")
        return await store.list_turn_inputs(turn_id)

    async def background_api(request: Request, call, *, missing: str):
        try:
            return await call
        except KeyError:
            raise HTTPException(404, missing)
        except SandboxProviderError as exc:
            request.state.log_context.update(error_code=exc.error_code,
                exception_type=type(exc.__cause__ or exc).__name__)
            raise HTTPException(503 if exc.retryable else 409, exc.error_code,
                headers={"Retry-After":"1"} if exc.retryable else None) from exc
        except httpx.HTTPError as exc:
            request.state.log_context.update(error_code="background_runtime_unavailable",
                exception_type=type(exc).__name__)
            raise HTTPException(502, "background_runtime_unavailable") from exc
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict")) from exc

    @app.get("/api/turns/{turn_id}/background-jobs")
    async def list_background_jobs(turn_id: str, request: Request):
        return await background_api(request,broker.background_jobs(turn_id,request.state.owner_id),
            missing="Turn not found")

    @app.post("/api/turns/{turn_id}/background-jobs/{job_id}/cancel")
    async def cancel_background_job(turn_id: str, job_id: str, request: Request):
        return await background_api(request,broker.cancel_background_job(turn_id,job_id,request.state.owner_id),
            missing="Turn or background job not found")

    @app.post("/api/turns/{turn_id}/background-jobs/{job_id}/stop")
    async def stop_background_service(turn_id: str, job_id: str, request: Request):
        return await background_api(request,broker.stop_background_service(turn_id,job_id,request.state.owner_id),
            missing="Turn or background job not found")

    @app.get("/api/turns/{turn_id}/events")
    async def events(turn_id: str, request: Request, after: int = 0):
        if not await store.get_turn_for_owner(turn_id, request.state.owner_id):
            raise HTTPException(404, "Turn not found")
        try:
            after = max(after, int(request.headers.get("last-event-id", "0")))
        except ValueError:
            raise HTTPException(422, "Invalid event cursor")
        async def stream():
            cursor = after;live_cursor='0-0'
            while not await request.is_disconnected():
                # Starlette cancels the stream on disconnect. Let a bounded DB
                # read release its connection before observing that cancellation.
                # Never shield the network wait or yield with a connection held.
                with anyio.fail_after(5, shield=True):
                    rows = await store.events_after(turn_id, cursor, 1000)
                for event in rows:
                    cursor = event.sequence
                    payload=event.payload
                    if event.kind.value=="text_delta" and event.item_id:
                        payload={**payload,"item_id":event.item_id}
                    yield f"id: {event.sequence}\nevent: {event.kind.value}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                with anyio.fail_after(5, shield=True):
                    turn = await store.get_turn(turn_id)
                if turn and turn.state.value in {"COMPLETED", "WAITING_USER", "FAILED", "CANCELLED", "PAUSED"}:
                    # Drain the final race with the state read without another blocking Redis wait.
                    if not rows:return
                    continue
                if len(rows)==1000:continue
                if store.events:
                    while not await request.is_disconnected():
                        durable,live_cursor,live=await store.events.wait_turn_activity(
                            turn_id,cursor,live_cursor)
                        execution_id=str(getattr(turn,'runtime_execution_id','') or '')
                        committed=int(getattr(turn,'runtime_sequence',0) or 0)
                        for value in live:
                            if value.get('kind')=='model_character_progress':
                                payload={key:value.get(key) for key in (
                                    'model_request_id','output_characters','response_characters')}
                                if (isinstance(payload['model_request_id'],str)
                                        and isinstance(payload['output_characters'],int)
                                        and isinstance(payload['response_characters'],int)):
                                    yield ("event: model_character_progress\ndata: "+
                                        json.dumps(payload,ensure_ascii=False)+"\n\n")
                                continue
                            if value.get('execution_id')!=execution_id:continue
                            parts=[part for part in value.get('parts',[]) if isinstance(part,dict)
                                and isinstance(part.get('sequence'),int)
                                and part['sequence']>committed and isinstance(part.get('text'),str)]
                            if not parts:continue
                            payload={'execution_id':execution_id,'sequence_start':parts[0]['sequence'],
                                'sequence_end':parts[-1]['sequence'],
                                'item_id':str(value.get('item_id') or ''),
                                'text':''.join(part['text'] for part in parts),'parts':parts}
                            yield f"event: live_text_delta\ndata: {json.dumps(payload,ensure_ascii=False)}\n\n"
                        if durable or not live or not store.events.available:break
                    if not store.events.available:
                        await asyncio.sleep(1)
                else:
                    await asyncio.sleep(0.25)
        return StreamingResponse(stream(), media_type="text/event-stream")

    @app.get("/api/turns/{turn_id}/events/history")
    async def event_history(turn_id: str, request: Request, after: int = 0, limit: int = 500):
        if not await store.get_turn_for_owner(turn_id, request.state.owner_id):
            raise HTTPException(404, "Turn not found")
        return await store.events_after(turn_id, after, min(max(limit, 1), 1000))

    async def sandbox_api(call):
        try:
            return await call
        except KeyError:
            raise HTTPException(404, "Sandbox or Thread not found")
        except SandboxProviderError as exc:
            raise HTTPException(409, exc.error_code)
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            raise HTTPException(404 if status == 404 else 502, "Sandbox runtime is unavailable")
        except httpx.HTTPError:
            raise HTTPException(502, "Sandbox runtime is unavailable")

    @app.get("/api/threads/{thread_id}/sandbox")
    async def sandbox_status(thread_id: str, request: Request):
        return await sandbox_api(inspector.status(thread_id, request.state.owner_id))

    @app.post("/api/threads/{thread_id}/sandbox/restore")
    async def sandbox_restore(thread_id: str, request: Request):
        await sandbox_api(inspector.restore(thread_id, request.state.owner_id,
            authenticated=bool(request.state.account)))
        return await sandbox_api(inspector.status(thread_id, request.state.owner_id))

    @app.get("/api/threads/{thread_id}/sandbox/files")
    async def sandbox_files(thread_id: str, request: Request, path: str = "project", depth: int = 2):
        return await sandbox_api(inspector.files(thread_id, request.state.owner_id, path, depth))

    @app.get("/api/threads/{thread_id}/sandbox/file")
    async def sandbox_file(thread_id: str, request: Request, path: str):
        data, mime = await sandbox_api(inspector.file(thread_id, request.state.owner_id, path))
        safe_inline = mime.startswith("text/") or mime in {"application/json", "application/xml"}
        return Response(data, media_type=mime if safe_inline else "application/octet-stream",
            headers={"Content-Disposition": content_disposition(Path(path).name, inline=safe_inline),
                "Content-Security-Policy": "sandbox; default-src 'none'"})

    @app.put("/api/threads/{thread_id}/sandbox/file")
    async def sandbox_write_file(thread_id: str, request: Request, path: str):
        data = await limited_body(request, settings.sandbox_inspect_max_file_bytes)
        return await sandbox_api(inspector.write_file(thread_id, request.state.owner_id,
            path, data, request.headers.get("content-type", "text/plain").split(";", 1)[0]))

    @app.get("/api/threads/{thread_id}/sandbox/processes")
    async def sandbox_processes(thread_id: str, request: Request):
        return await sandbox_api(inspector.processes(thread_id, request.state.owner_id))

    @app.post("/api/threads/{thread_id}/sandbox/processes/{pid}/stop")
    async def sandbox_stop_process(thread_id: str, pid: int, request: Request):
        return await sandbox_api(inspector.stop_process(thread_id, request.state.owner_id, pid))

    @app.get("/api/threads/{thread_id}/sandbox/ports")
    async def sandbox_ports(thread_id: str, request: Request):
        return await sandbox_api(inspector.ports(thread_id, request.state.owner_id))

    @app.get("/api/threads/{thread_id}/sandbox/audit")
    async def sandbox_audit(thread_id: str, request: Request):
        if not await store.get_visible_thread(thread_id, request.state.owner_id):
            raise HTTPException(404, "Thread not found")
        return {"items": await store.list_sandbox_audit(thread_id, request.state.owner_id)}

    @app.get("/api/threads/{thread_id}/sandbox/managed-changes")
    async def sandbox_managed_changes(thread_id: str, request: Request):
        return await sandbox_api(inspector.managed_changes(thread_id, request.state.owner_id))

    @app.post("/api/threads/{thread_id}/sandbox/takeover")
    async def sandbox_takeover(thread_id: str, request: Request, interrupt: bool = False):
        network_access = "public" if request.state.account else "restricted"
        return await sandbox_api(inspector.takeover(thread_id, request.state.owner_id,
            network_access=network_access, interrupt=interrupt))

    @app.post("/api/threads/{thread_id}/sandbox/release")
    async def sandbox_release(thread_id: str, request: Request,
                              value: SandboxReleaseRequest = SandboxReleaseRequest()):
        return await sandbox_api(inspector.release(thread_id, request.state.owner_id,
            managed_action=value.managed_action,allow_checkpoint_loss=value.allow_checkpoint_loss))

    @app.post("/api/threads/{thread_id}/sandbox/terminal-ticket")
    async def sandbox_terminal_ticket(thread_id: str, request: Request):
        return await sandbox_api(inspector.terminal_ticket(thread_id, request.state.owner_id))

    @app.post("/api/threads/{thread_id}/sandbox/ports/{port}/grant")
    async def sandbox_port_grant(thread_id: str, port: int, request: Request,
                                 require_html:bool=False):
        value = await sandbox_api(inspector.create_port_grant(thread_id,
            request.state.owner_id, port,require_html=require_html))
        return {**value, "preview_url": f"api/sandbox-preview/{value['id']}/"}

    @app.delete("/api/sandbox-preview/{grant_id}")
    async def revoke_sandbox_port_grant(grant_id: str, request: Request):
        if not await store.revoke_sandbox_port_grant(grant_id, request.state.owner_id):
            raise HTTPException(404, "Sandbox port grant not found")
        return {"revoked": True}

    def filtered_proxy_headers(headers, *, request_headers: bool) -> dict[str, str]:
        blocked = {"connection", "proxy-connection", "keep-alive", "transfer-encoding", "upgrade",
            "host", "cookie", "authorization", "proxy-authorization"}
        if not request_headers:
            blocked |= {"content-length", "content-encoding", "set-cookie", "x-frame-options"}
        return {key: value for key, value in headers.items() if key.lower() not in blocked}

    @app.api_route("/api/sandbox-preview/{grant_id}/{path:path}",
        methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    async def sandbox_port_preview(grant_id: str, path: str, request: Request):
        try:
            grant, endpoint, endpoint_headers = await inspector.port_endpoint(
                grant_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Sandbox port preview not found")
        except (httpx.HTTPError, RuntimeError):
            raise HTTPException(502, "Sandbox port is unavailable")
        target = sandbox_preview_target(endpoint, path, request.url.query)
        body = await limited_body(request, 16 * 1024 * 1024)
        client = observed_async_client('sandbox-runtime',headers=endpoint_headers, timeout=60,
            follow_redirects=False, trust_env=False)
        try:
            upstream = await client.send(client.build_request(request.method, target,
                headers=filtered_proxy_headers(request.headers, request_headers=True),
                content=body), stream=True)
        except Exception:
            await client.aclose()
            raise HTTPException(502, "Sandbox port is unavailable")
        content_type = upstream.headers.get("content-type", "application/octet-stream")
        prefix = cookie_path(request).rstrip("/") + f"/api/sandbox-preview/{grant_id}/"
        if request.method != "HEAD" and content_type.startswith(("text/html", "text/css")):
            data = await upstream.aread(); await upstream.aclose(); await client.aclose()
            if len(data) > 8 * 1024 * 1024:
                raise HTTPException(413, "Sandbox preview document is too large")
            text = data.decode(errors="replace")
            if content_type.startswith("text/html"):
                for attribute in ("src", "href", "action"):
                    text = text.replace(f'{attribute}="/', f'{attribute}="{prefix}')
                    text = text.replace(f"{attribute}='/", f"{attribute}='{prefix}")
                base = f'<base href="{prefix}">'
                text = text.replace("<head>", "<head>" + base, 1) if "<head>" in text else base + text
            else:
                text = text.replace("url(/", f"url({prefix}")
            headers = filtered_proxy_headers(upstream.headers, request_headers=False)
            headers["Content-Security-Policy"] = ("default-src 'self' data: blob:; script-src 'self' 'unsafe-inline' "
                "'unsafe-eval' blob:; style-src 'self' 'unsafe-inline'; connect-src 'self' ws: wss:; frame-ancestors 'self'")
            return Response(text, status_code=upstream.status_code,
                media_type=content_type.split(";", 1)[0], headers=headers)

        async def stream_upstream():
            try:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
            except Exception as exc:
                event("sandbox.port_stream.failed", level=logging.WARNING, exc=exc,
                    reason=type(exc).__name__)
                logger.exception("Sandbox port response stream failed", extra={"grant_id": grant_id})
                raise
            finally:
                await upstream.aclose(); await client.aclose()
        headers = filtered_proxy_headers(upstream.headers, request_headers=False)
        location = upstream.headers.get("location")
        if location:
            parsed_location = urlsplit(location)
            redirected = parsed_location.path.lstrip("/")
            if parsed_location.query:
                redirected += "?" + parsed_location.query
            headers["Location"] = prefix + redirected
        return StreamingResponse(stream_upstream(), status_code=upstream.status_code,
            media_type=content_type.split(";", 1)[0], headers=headers)

    async def websocket_owner(websocket: WebSocket) -> str:
        origin = websocket.headers.get("origin")
        if origin and urlsplit(origin).netloc != websocket.headers.get("host"):
            raise ValueError("cross_site_websocket_rejected")
        ingress = websocket.headers.get("x-updream-ingress", "direct").strip().lower()
        account, _ = await account_auth.resolve(websocket.cookies.get(AUTH_COOKIE))
        if account:
            return account.owner_id
        if ingress != "direct":
            raise ValueError("authentication_required")
        owner_id, _, new_session = sessions.resolve(websocket.cookies.get(COOKIE))
        if new_session:
            raise ValueError("browser_session_required")
        return owner_id

    async def relay_websockets(browser: WebSocket, upstream) -> None:
        async def to_browser():
            async for message in upstream:
                if isinstance(message, bytes):
                    await browser.send_bytes(message)
                else:
                    await browser.send_text(message)

        async def to_upstream():
            while True:
                message = await browser.receive()
                if message["type"] == "websocket.disconnect":
                    return
                if message.get("bytes") is not None:
                    await upstream.send(message["bytes"])
                elif message.get("text") is not None:
                    await upstream.send(message["text"])

        first = asyncio.create_task(to_browser())
        second = asyncio.create_task(to_upstream())
        done, pending = await asyncio.wait({first, second}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            exception = task.exception() if not task.cancelled() else None
            if exception and not isinstance(exception, WebSocketDisconnect):
                raise exception

    @app.websocket("/api/threads/{thread_id}/sandbox/terminal")
    async def sandbox_terminal(websocket: WebSocket, thread_id: str, ticket: str, since: int = 0):
        try:
            owner_id = await websocket_owner(websocket)
            ticket_value = inspector.tickets.verify(ticket)
            if ticket_value.get("thread_id") != thread_id or ticket_value.get("owner_id") != owner_id:
                raise ValueError("terminal_ticket_mismatch")
            connection = await inspector.terminal_connection(ticket, owner_id, since)
            async with connection as upstream:
                await websocket.accept()
                async def heartbeat():
                    while True:
                        await asyncio.sleep(max(1,sandbox_duration(settings,
                            pool.backend.provider,"sandbox_control_ttl_seconds")/3))
                        await inspector.heartbeat(thread_id,owner_id)
                heartbeat_task=asyncio.create_task(heartbeat(),name="sandbox-terminal-heartbeat")
                try:await relay_websockets(websocket, upstream)
                finally:
                    heartbeat_task.cancel()
                    await asyncio.gather(heartbeat_task,return_exceptions=True)
        except (ValueError, KeyError) as exc:
            event("sandbox.terminal.rejected", level=logging.WARNING,
                thread_id=thread_id, reason=public_exception_code(exc,"sandbox_terminal_rejected"))
            await websocket.close(code=4403)
        except WebSocketDisconnect:
            return
        except Exception as exc:
            event("sandbox.terminal.relay_failed", level=logging.WARNING,
                thread_id=thread_id, exc=exc)
            with suppress(Exception):
                await websocket.close(code=1011)

    @app.websocket("/api/sandbox-preview/{grant_id}/{path:path}")
    async def sandbox_port_preview_websocket(websocket: WebSocket, grant_id: str, path: str):
        try:
            owner_id = await websocket_owner(websocket)
            _, endpoint, endpoint_headers = await inspector.port_endpoint(grant_id, owner_id)
            target = ("wss://" if endpoint.startswith("https://") else "ws://") + endpoint.split("://", 1)[1]
            target = urljoin(target.rstrip("/") + "/", path or "")
            if websocket.url.query:
                target += "?" + websocket.url.query
            requested = [value.strip() for value in websocket.headers.get(
                "sec-websocket-protocol", "").split(",") if value.strip()]
            async with websocket_connect(target,
                    additional_headers=websocket_endpoint_headers(endpoint_headers),
                    subprotocols=requested or None, max_size=64 * 1024 * 1024,
                    open_timeout=20, ping_interval=20, ping_timeout=20) as upstream:
                await websocket.accept(subprotocol=upstream.subprotocol)
                await relay_websockets(websocket, upstream)
        except (ValueError, KeyError) as exc:
            event("sandbox.port_websocket.rejected", level=logging.WARNING,
                reason=public_exception_code(exc,"sandbox_port_rejected"))
            await websocket.close(code=4403)
        except WebSocketDisconnect:
            return
        except Exception as exc:
            event("sandbox.port_websocket.relay_failed", level=logging.WARNING,
                exc=exc)
            with suppress(Exception):
                await websocket.close(code=1011)

    @app.post("/api/uploads")
    async def upload(request: Request, name: str, mime: str = "application/octet-stream"):
        if not valid_filename(name):
            raise HTTPException(400, "Invalid filename")
        data = await limited_body(request, settings.max_attachment_bytes)
        if (digest := getattr(request.state, "task_body_digest", None)) is not None:
            if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), digest):
                raise HTTPException(401, "task_content_digest_invalid")
        object_ref, digest = await asyncio.to_thread(objects.put, data)
        attachment = Attachment(name=name, object_ref=object_ref, sha256=digest, size=len(data),
            mime=MimeRegistry.iso_image_mime(data) or mime)
        await store.record_upload(request.state.owner_id, attachment)
        return attachment

    async def immutable_object_response(value, *, maximum: int, request: Request,
                                        filename: str, inline: bool):
        size = await asyncio.to_thread(objects.size, value.object_ref, maximum=maximum)
        etag = '"' + value.sha256 + '"'
        cache_headers = {"ETag":etag,"Accept-Ranges":"bytes",
            "Cache-Control":"private, max-age=31536000, immutable"}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=cache_headers)
        try:
            selected = requested_byte_range(request.headers.get("range", ""), size)
        except ValueError:
            raise HTTPException(416, "invalid_byte_range", headers={"Content-Range":f"bytes */{size}"})
        start, end = selected or (0, max(0, size - 1))
        safe_inline = inline and (value.mime in SAFE_INLINE_MIMES or
            value.mime.startswith(("video/", "audio/")))
        destination = request.headers.get("sec-fetch-dest","")
        # Cross-origin fetch/document renderers require CORS. Keep these on the proxy.
        if (transfers.available() and size >= 1024**2 and request.query_params.get("proxy")!="1"
                and (destination in {"document","image","audio","video"}
                     or (not inline and not destination and request.url.path.startswith("/api/"))
                     or request.query_params.get("direct")=="1")
                and (not inline or safe_inline) and not filename.lower().endswith(".skill.zip")):
            try:
                url = await asyncio.to_thread(transfers.download,request.state.owner_id,value,
                    content_disposition(filename,inline=safe_inline),
                    value.mime if safe_inline else "application/octet-stream")
                return Response(status_code=302,headers={"Location":url,"Cache-Control":"private, no-store",
                    "Referrer-Policy":"no-referrer"})
            except Exception as exc:
                event("object.download.proxy_fallback",level=30,exc=exc)
        if size == 0:
            headers = {**cache_headers,
                "Content-Disposition":content_disposition(filename, inline=safe_inline),
                "Content-Security-Policy":"sandbox; default-src 'none'",
                "Content-Length":"0"}
            media_type = value.mime if safe_inline or not inline else "application/octet-stream"
            return Response(b"", media_type=media_type, headers=headers)
        headers = {**cache_headers,
            "Content-Disposition":content_disposition(filename, inline=safe_inline),
            "Content-Security-Policy":"sandbox; default-src 'none'",
            "Content-Length":str(end - start + 1)}
        if selected:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        media_type = value.mime if safe_inline or not inline else "application/octet-stream"
        return StreamingResponse(objects.iter_bytes(value.object_ref, maximum=maximum,
            start=start, end=end), status_code=206 if selected else 200,
            media_type=media_type, headers=headers)

    @app.get("/api/threads/{thread_id}/items/{item_id}/attachments/{position}")
    async def message_attachment(thread_id: str, item_id: str, position: int, request: Request,
                                 inline: bool = False, preview: bool = False):
        owner = request.state.owner_id
        if not await store.get_visible_thread(thread_id, owner):
            raise HTTPException(404, "Attachment not found")
        value = await store.message_attachment(thread_id, item_id, position, owner)
        if not value:
            raise HTTPException(404, "Attachment not found")
        maximum = settings.max_attachment_bytes
        mime = MimeRegistry.normalize(value.mime)
        value.mime = mime if re.fullmatch(r"[a-z0-9.+_-]+/[a-z0-9.+_-]+", mime) else "application/octet-stream"
        if preview:
            return await presentation_response(value, value.name, maximum, "attachment", item_id)
        return await immutable_object_response(value, maximum=maximum, request=request,
                                               filename=value.name, inline=inline)

    @app.get("/api/artifacts/{artifact_id}")
    async def artifact(artifact_id: str, request: Request, inline: bool = False):
        value = await store.get_artifact_for_owner(artifact_id, request.state.owner_id)
        if not value:
            raise HTTPException(404, "Artifact not found")
        filename = Path(value.path).name
        return await immutable_object_response(value, maximum=settings.max_artifact_bytes,
            request=request, filename=filename, inline=inline)

    async def artifact_site_preview_response(artifact_id: str, path: str, request: Request):
        try:
            path = safe_site_path(path.strip("/") or "index.html")
            value = await store.artifact_site_file(artifact_id, path, request.state.owner_id)
        except ValueError:
            value = None
        if not value:
            raise HTTPException(404, "Site preview file not found")
        data = await asyncio.to_thread(objects.get, value["object_ref"], maximum=value["size"])
        if len(data) != value["size"] or hashlib.sha256(data).hexdigest() != value["sha256"]:
            raise HTTPException(409, "Site preview identity mismatch")
        headers = {"Cache-Control":"private, no-cache", "ETag":'"' + value["sha256"] + '"'}
        if value["mime"] == "text/html":
            data = isolated_site_html(data)
            headers["ETag"] = '"' + isolated_site_etag(value["sha256"]) + '"'
            headers["Content-Security-Policy"] = ("sandbox allow-scripts allow-forms allow-modals "
                "allow-pointer-lock allow-downloads; default-src 'self' data: blob:; "
                "script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                "font-src 'self' data:; media-src 'self' data: blob:; connect-src 'self'; "
                "worker-src 'self' blob:")
        return Response(data, media_type=value["mime"], headers=headers)

    @app.get("/api/artifacts/{artifact_id}/site-preview/")
    async def artifact_site_preview_index(artifact_id: str, request: Request):
        return await artifact_site_preview_response(artifact_id, "index.html", request)

    @app.get("/api/artifacts/{artifact_id}/site-preview/{path:path}")
    async def artifact_site_preview_file(artifact_id: str, path: str, request: Request):
        return await artifact_site_preview_response(artifact_id, path, request)

    @app.get("/api/project-files/{file_id}")
    async def project_file(file_id: str, request: Request, inline: bool = False):
        value = await store.get_project_file_for_owner(file_id, request.state.owner_id)
        if not value:
            raise HTTPException(404, "Project file not found")
        maximum = settings.max_attachment_bytes if value.source_type == "upload" else settings.max_artifact_bytes
        filename = Path(value.path).name
        return await immutable_object_response(value, maximum=maximum, request=request,
            filename=filename, inline=inline)

    async def public_site_response(slug: str, path: str, request: Request):
        try:
            path = path.strip("/") or "index.html"
            if path.endswith("/"):
                path += "index.html"
            path = safe_site_path(path)
            value = await store.public_site_file(slug, path)
        except ValueError:
            value = None
        if not value:
            raise HTTPException(404, "Published site file not found")
        source_size = value["size"]
        try:
            if await asyncio.to_thread(objects.size,value["object_ref"],maximum=settings.max_artifact_bytes)!=source_size:
                raise ValueError("published_site_object_size_mismatch")
        except Exception:
            raise HTTPException(503,"Published site file is temporarily unavailable")
        is_html = value["mime"] == "text/html"
        size = source_size + (len(ISOLATED_SITE_STORAGE_SHIM) if is_html else 0)
        etag_value = isolated_site_etag(value["sha256"]) if is_html else value["sha256"]
        etag = '"' + etag_value + '"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag":etag, "Cache-Control":"no-cache"})
        try:
            selected = None if is_html else requested_byte_range(request.headers.get("range", ""), size)
        except ValueError:
            raise HTTPException(416, "invalid_byte_range", headers={"Content-Range":f"bytes */{size}"})
        start, end = selected or (0, size - 1)
        headers = {"ETag":etag, "Accept-Ranges":"bytes", "Cache-Control":"no-cache",
            "Content-Length":str(end - start + 1), "X-Published-Site-Version":value["version_id"]}
        if selected:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        if is_html:
            headers["Content-Security-Policy"] = ("sandbox allow-scripts allow-forms allow-modals "
                "allow-pointer-lock allow-downloads; default-src 'self' data: blob:; "
                "script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                "font-src 'self' data:; media-src 'self' data: blob:; "
                "connect-src 'self'; worker-src 'self' blob:; frame-ancestors *")
        def content():
            if is_html:
                yield ISOLATED_SITE_STORAGE_SHIM
                yield from objects.iter_bytes(value["object_ref"], maximum=settings.max_artifact_bytes,
                    start=0, end=source_size - 1)
            else:
                yield from objects.iter_bytes(value["object_ref"], maximum=settings.max_artifact_bytes,
                    start=start, end=end)
        return StreamingResponse(content(), status_code=206 if selected else 200,
            media_type=value["mime"], headers=headers)

    @app.get("/sites/{slug}/")
    async def public_site_index(slug: str, request: Request):
        return await public_site_response(slug, "index.html", request)

    @app.get("/sites/{slug}/{path:path}")
    async def public_site_file(slug: str, path: str, request: Request):
        return await public_site_response(slug, path, request)

    @app.get("/api/previews/{source}/{file_id}")
    async def document_preview(source: str, file_id: str, request: Request):
        if source == "artifact":
            value = await store.get_artifact_for_owner(file_id, request.state.owner_id)
            maximum = settings.max_artifact_bytes
            filename = Path(value.path).name if value else ""
        elif source == "project-file":
            value = await store.get_project_file_for_owner(file_id, request.state.owner_id)
            maximum = (settings.max_attachment_bytes if value and value.source_type == "upload"
                else settings.max_artifact_bytes)
            filename = Path(value.path).name if value else ""
        else:
            raise HTTPException(404, "Preview source not found")
        if not value:
            raise HTTPException(404, "Preview file not found")
        return await presentation_response(value, filename, maximum, source, file_id)

    async def presentation_response(value, filename, maximum, source, file_id):
        if not is_presentation(filename, value.mime):
            raise HTTPException(415, "Preview format is not supported by this endpoint")
        data = await asyncio.to_thread(objects.get, value.object_ref, maximum=maximum)
        try:
            pdf = await asyncio.to_thread(presentation_pdf, data, filename=filename, mime=value.mime,
                digest=value.sha256, cache_root=settings.data_root / "preview-cache", maximum=maximum)
        except (ValueError, RuntimeError, OSError) as exc:
            unavailable=isinstance(exc,OSError)
            event("document.preview.failed", level=40, source=source, file_id=file_id,
                error_code='preview_dependency_unavailable' if unavailable else
                    'presentation_conversion_failed',exc=exc)
            raise HTTPException(503 if unavailable else 422,
                "Preview service is temporarily unavailable" if unavailable else
                public_exception_code(exc,"presentation_conversion_failed"))
        return Response(pdf, media_type="application/pdf",
            headers={"Content-Disposition": content_disposition(Path(filename).stem + ".pdf", inline=True),
                     "Content-Security-Policy": "sandbox; default-src 'none'",
                     "Cache-Control": "private, max-age=3600"})

    @app.post("/api/project-files/{file_id}/rename")
    async def rename_project_file(file_id: str, value: ProjectFileRename, request: Request):
        current = await store.get_project_file_for_owner(file_id, request.state.owner_id)
        if not current:
            raise HTTPException(404, "Project file not found")
        await ensure_project_files_mutable(current.thread_id, request.state.owner_id)
        try:
            path = managed_project_path(value.path)
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        if path.split("/", 1)[0] != current.path.split("/", 1)[0]:
            raise HTTPException(422, "Project file category cannot change during rename")
        try:
            return await store.rename_project_file(file_id, request.state.owner_id, path)
        except KeyError:
            raise HTTPException(404, "Project file not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.post("/api/project-files/{file_id}/restore")
    async def restore_project_file(file_id: str, request: Request):
        try:
            current = await store.get_project_file_for_owner(file_id, request.state.owner_id)
            if not current:
                raise KeyError("project_file_not_found")
            await ensure_project_files_mutable(current.thread_id, request.state.owner_id)
            value, created = await store.restore_project_file_version(file_id, request.state.owner_id)
            return {"file": value, "created": created}
        except KeyError:
            raise HTTPException(404, "Project file not found")

    @app.get("/api/project-file-versions/compare")
    async def compare_project_files(left_id: str, right_id: str, request: Request):
        left = await store.get_project_file_for_owner(left_id, request.state.owner_id)
        right = await store.get_project_file_for_owner(right_id, request.state.owner_id)
        if not left or not right:
            raise HTTPException(404, "Project file not found")
        if left.thread_id != right.thread_id or left.path != right.path:
            raise HTTPException(422, "Project file versions must belong to the same path")
        result = {"left": left, "right": right, "diff": "", "diff_available": False,
            "reason": "binary_or_large"}
        textual = (left.mime.startswith("text/") or left.mime in {"application/json", "application/xml"})
        if textual and max(left.size, right.size) <= 1024 * 1024:
            left_data = await asyncio.to_thread(objects.get, left.object_ref, maximum=1024 * 1024)
            right_data = await asyncio.to_thread(objects.get, right.object_ref, maximum=1024 * 1024)
            if (hashlib.sha256(left_data).hexdigest() != left.sha256
                    or hashlib.sha256(right_data).hexdigest() != right.sha256):
                raise HTTPException(409, "Project file object identity mismatch")
            diff = "".join(difflib.unified_diff(left_data.decode(errors="replace").splitlines(True),
                right_data.decode(errors="replace").splitlines(True),
                fromfile=f"v{left.version}", tofile=f"v{right.version}"))
            result.update({"diff": diff[:200_000], "diff_available": True, "reason": ""})
        return result

    @app.delete("/api/project-files/{file_id}")
    async def delete_project_file(file_id: str, request: Request):
        try:
            current = await store.get_project_file_for_owner(file_id, request.state.owner_id)
            if not current:
                raise KeyError("project_file_not_found")
            await ensure_project_files_mutable(current.thread_id, request.state.owner_id)
            return await store.delete_project_file(file_id, request.state.owner_id)
        except KeyError:
            raise HTTPException(404, "Project file not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    web_root = resource_path("web")
    static = web_root / "dist" if (web_root / "dist" / "index.html").is_file() else web_root
    served_web_digest=web_distribution_digest(static)
    if settings.web_dist_digest and served_web_digest!=settings.web_dist_digest:
        raise ValueError("Configured frontend distribution digest does not match served files")
    app.state.web_dist_digest=served_web_digest
    if (static / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

    @app.get("/", response_class=HTMLResponse)
    async def index():
        return (static / "index.html").read_text()

    async def task_principal(request, extern_user_id=None, *, create=False, upload_body=False):
        if request.url.path.startswith("/api/"):
            return request.state.owner_id, ""
        appid = request.state.task_appid
        if not upload_body:
            actual_digest = hashlib.sha256(await request.body()).hexdigest()
            if not hmac.compare_digest(actual_digest, request.state.task_body_digest):
                raise HTTPException(401, "task_content_digest_invalid")
        query_ids = request.query_params.getlist("extern_user_id")
        if len(query_ids) > 1 or (query_ids and extern_user_id is not None and query_ids[0] != extern_user_id):
            raise HTTPException(422, "extern_user_id_conflict")
        extern_user_id = extern_user_id if extern_user_id is not None else (query_ids[0] if query_ids else None)
        if (not extern_user_id or extern_user_id != extern_user_id.strip()
                or len(extern_user_id) > 160 or any(ord(value) < 32 for value in extern_user_id)):
            raise HTTPException(422, "extern_user_id_required")
        owner_id = await store.external_task_owner(appid, extern_user_id, create=create)
        request.state.owner_id = owner_id
        return owner_id, appid

    async def require_task(task_id, request):
        owner_id, _ = await task_principal(request)
        if not await store.get_internal_task(task_id, owner_id):
            raise HTTPException(404, "task_not_found")
        return owner_id

    def task_projection_headers(generation, poll_after_ms=0):
        return {"ETag":f'"task-generation-{generation}"',
            "Cache-Control":"private, no-cache",
            "X-Task-Poll-After-Ms":str(max(0, int(poll_after_ms or 0)))}

    def requested_task_generation(request):
        value=request.headers.get("if-none-match", "").strip()
        match=re.fullmatch(r'W/?"task-generation-([0-9]+)"',value) or re.fullmatch(
            r'"task-generation-([0-9]+)"',value)
        return int(match.group(1)) if match else None

    @app.get("/api/tasks")
    @app.get("/internal/v1/tasks")
    async def list_internal_tasks_route(request: Request):
        owner_id, _ = await task_principal(request)
        try:
            limit=int(request.query_params.get("limit","20"))
            if not 1<=limit<=50:raise ValueError("task_list_limit_invalid")
            cursor=request.query_params.get("cursor","")
            before_created_at,before_id=(decode_task_list_cursor(cursor) if cursor else (None,""))
        except ValueError as exc:
            raise HTTPException(422,public_exception_code(exc,"task_list_limit_invalid")) from exc
        items,has_more=await store.list_internal_tasks(owner_id,limit,
            before_created_at=before_created_at,before_id=before_id)
        next_cursor=(encode_task_list_cursor(items[-1]["created_at"],items[-1]["task_id"])
                     if has_more and items else "")
        return {"items":items,"next_cursor":next_cursor,"has_more":has_more}

    @app.get("/api/tasks/catalog")
    @app.get("/internal/v1/tasks/catalog")
    async def internal_task_catalog(request: Request):
        client_id=""
        if request.url.path.startswith("/internal/"):
            _,client_id=await task_principal(request)
        maximum_priority=(int(settings.internal_task_clients[client_id].get(
            "max_priority",settings.turn_priority_levels)) if client_id
            else settings.turn_priority_levels)
        harnesses = [row for row in catalog.public() if row.get("available") is not False]
        return {"harnesses":harnesses,"max_priority":maximum_priority,"attachment_limits":attachment_limits,
            "polling":{"list_min_ms":settings.task_poll_list_min_milliseconds,
                "list_max_ms":settings.task_poll_list_max_milliseconds,
                "hidden_min_ms":settings.task_poll_hidden_min_milliseconds,
                "hidden_max_ms":settings.task_poll_hidden_max_milliseconds,
                "debug_min_ms":settings.task_debug_poll_min_milliseconds,
                "debug_max_ms":settings.task_debug_poll_max_milliseconds,
                "debug_session_seconds":settings.task_debug_session_seconds},
            "operations": [{"descriptor_id": value.id,
            "descriptor_version": value.version, "descriptor_digest": value.digest}
            for value in job_catalog.payload.operations]}

    @app.get("/api/tasks/statuses")
    @app.get("/internal/v1/tasks/statuses")
    async def internal_task_statuses(request:Request):
        owner_id,_=await task_principal(request)
        identities=[value for value in request.query_params.get("ids","").split(",") if value]
        if (not identities or len(identities)>50 or len(set(identities))!=len(identities)
                or any(not re.fullmatch(r"[0-9a-f]{32}",value) for value in identities)):
            raise HTTPException(422,"task_status_ids_invalid")
        if not task_projection_cache:return {"statuses":{}}
        try:statuses=await task_projection_cache.read_statuses(owner_id,identities)
        except TaskProjectionCacheUnavailable:
            return JSONResponse({"detail":"task_projection_temporarily_unavailable"},status_code=503,
                headers={"Retry-After":"2"})
        return {"statuses":statuses}

    @app.post("/api/tasks", status_code=202)
    @app.post("/internal/v1/tasks", status_code=202)
    async def submit_internal_task(value: InternalTaskCreate, request: Request):
        if hasattr(request.state, "task_appid") and value.extern_user_id is None:
            raise HTTPException(422, "extern_user_id_required")
        owner_id, client_id = await task_principal(request, value.extern_user_id, create=True)
        check_attachment_count(value)
        if not await store.attachments_owned(owner_id, value.attachments):
            raise HTTPException(404, "attachment_not_found")
        if sum(item.size for item in value.attachments) > settings.max_attachment_bytes:
            raise HTTPException(422, "attachment_size_limit")
        try:
            harness = value.harness or Harness.CODEX
            profile = catalog.resolve(harness, value.model, value.reasoning_level)
            if value.delivery_mode != "start":
                raise ValueError("task_delivery_mode_invalid")
            digest = canonical_digest(value.model_dump(mode="json", exclude={"extern_user_id"}))
            maximum_priority=(int(settings.internal_task_clients[client_id].get(
                "max_priority",settings.turn_priority_levels)) if client_id
                else settings.turn_priority_levels)
            if value.priority is not None and value.priority>maximum_priority:
                raise ValueError("task_priority_invalid")
            priority=(value.priority if value.priority is not None else 1) if client_id else value.priority
            if value.operation and (value.operation.kind != JobKind.OPERATION or value.operation.input_artifacts
                    or not set(value.input_roles) <= {item.name for item in value.attachments}):
                raise ValueError("task_operation_input_invalid")
            fallback=value.message[:72]+("…" if len(value.message)>72 else "")
            task_id = await store.reserve_internal_task(owner_id, client_id, value.idempotency_key,
                digest, profile, value.title or fallback,priority=priority,
                expected_deliverables=value.deliverables,
                execution_kind="operation" if value.operation else "agent",
                global_limit=settings.internal_task_queue_global_limit,
                app_limit=settings.internal_task_queue_app_limit,
                owner_limit=settings.internal_task_queue_owner_limit)
            network_access = (settings.internal_task_clients[client_id].get("network_access", "restricted")
                              if client_id else "public" if getattr(request.state, "account", None)
                              else "restricted")
            turn_value = TurnCreate.model_validate(
                value.model_dump(exclude={"extern_user_id", "title", "priority", "operation",
                    "input_roles","deliverables"}))
            if value.operation:
                origin, _, _ = await store.create_turn(task_id, turn_value, profile, owner_id, task_anchor=True)
                identifiers = await store.bind_internal_task_inputs(origin.id, value.attachments)
                inputs = [JobArtifactInput(artifact_id=identifiers[name], artifact_role=role)
                          for name, role in value.input_roles.items()]
                job = value.operation.model_copy(update={"input_artifacts": tuple(inputs)})
                await job_coordinator.prepare_group(owner_id, JobGroupCreate(thread_id=task_id,
                    origin_turn_id=origin.id, idempotency_key="task-operation-" + task_id,
                    jobs=(job,), suppress_continuation=True))
            else:
                await broker.submit(task_id, turn_value, network_access=network_access,
                    account_owner=account_owner(request), browser_owner=getattr(request.state, "browser_owner_id", ""))
            await store.mark_internal_task_projection(task_id,urgency=0,delay_milliseconds=0)
        except KeyError as exc:
            raise HTTPException(422, public_exception_code(exc, "task_operation_invalid")) from exc
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc, "task_request_invalid")) from exc
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc, "task_conflict")) from exc
        return {"task_id": task_id}

    @app.post("/api/uploads/{action}")
    @app.post("/internal/v1/tasks/uploads/{action}")
    async def transfer_part(action:str, request:Request, digest:str, size:int, name:str,
                            mime:str="application/octet-stream", number:int=0, thread_id:str=""):
        if action not in {"prepare","part","complete"} or not valid_filename(name) or len(mime)>200:
            raise HTTPException(422,"invalid_upload")
        data = await limited_body(request, transfers.part if action=="part" else 0)
        internal = request.url.path.startswith("/internal/")
        if internal and (thread_id or not hmac.compare_digest(hashlib.sha256(data).hexdigest(),request.state.task_body_digest)):
            raise HTTPException(401,"task_content_digest_invalid")
        owner,_ = await task_principal(request,create=True,upload_body=True)
        if thread_id and not await store.get_visible_thread(thread_id,owner):
            raise HTTPException(404,"Thread not found")
        reuse = request.query_params.get("reuse") == "1" and action in {"prepare", "complete"}
        if reuse:
            if not re.fullmatch("[a-f0-9]{64}", digest) or not 0 < size <= settings.max_attachment_bytes:
                raise HTTPException(422, "invalid_upload")
            owned = await store.reusable_upload(owner, digest, size)
            if action == "prepare" and (owned or size < 1024**2):
                return JSONResponse({"reusable": True} if owned else {"fallback": True},
                                    headers={"Cache-Control": "no-store"})
        try:
            if reuse and action == "complete":
                # Re-authorize even when the caller skips prepare or switches accounts.
                result = await asyncio.to_thread(transfers.reusable_header, digest, size) if owned else None
                if result is None:
                    return JSONResponse({"reusable": False}, headers={"Cache-Control": "no-store"})
            else:
                result = await asyncio.to_thread(transfers.exchange,owner,digest,size,action,number,data,
                    request.query_params.get("direct")=="1")
        except HTTPException:
            raise
        except Exception as exc:
            event("transfer.operation.failed",level=30,exc=exc,error_code="transfer_temporarily_unavailable")
            raise HTTPException(503,"transfer_temporarily_unavailable") from None
        if action!="complete":
            return JSONResponse(result,headers={"Cache-Control":"no-store"})
        mime = MimeRegistry.iso_image_mime(result) or mime
        reference = "sha256:"+digest
        if thread_id:
            await ensure_project_files_mutable(thread_id,owner)
            value,_ = await store.register_project_file(thread_id,path=managed_project_path("assets/"+name,upload=True),
                source_type="upload",source_turn_id="",sha256=digest,size=size,mime=mime,object_ref=reference)
            return value
        attachment=Attachment(name=name,object_ref=reference,sha256=digest,size=size,mime=mime)
        await store.record_upload(owner,attachment)
        return attachment

    @app.post("/internal/v1/tasks/uploads", status_code=201)
    async def upload_internal_task_file(request: Request, name: str, mime: str = "application/octet-stream"):
        await task_principal(request, create=True, upload_body=True)
        return await upload(request, name, mime)

    @app.get("/api/tasks/{task_id}")
    @app.get("/internal/v1/tasks/{task_id}")
    async def get_internal_task_route(task_id: str, request: Request):
        owner_id, _ = await task_principal(request)
        if task_projection_cache:
            known=requested_task_generation(request)
            try:
                cached=await task_projection_cache.read(owner_id,task_id,
                    known_generation=known)
            except TaskProjectionCacheUnavailable:
                return JSONResponse({"detail":"task_projection_temporarily_unavailable"},status_code=503,
                    headers={"Retry-After":"2"})
            if cached and cached["state"]=="not_modified":
                return Response(status_code=304,headers=task_projection_headers(
                    cached["generation"]))
            if cached and cached["state"]=="ready":
                body=cached["body"]
                return JSONResponse(body,headers=task_projection_headers(cached["generation"],
                    body.get("poll_after_ms",0)))
            if cached and cached["state"]=="pending":
                return JSONResponse({"task_id":task_id,"status":"PROJECTION_PENDING",
                    "generation":cached["generation"],"retry_after_ms":1000},status_code=202,
                    headers={"Retry-After":"1","X-Task-Poll-After-Ms":"1000"})
            if cached and cached["state"]=="stale":
                try:await task_projection_cache.delete(owner_id,task_id)
                except TaskProjectionCacheUnavailable:
                    return JSONResponse({"detail":"task_projection_temporarily_unavailable"},status_code=503,
                        headers={"Retry-After":"2"})
            if not await store.get_internal_task(task_id, owner_id):
                raise HTTPException(404, "task_not_found")
            generation=await store.mark_internal_task_projection(task_id,urgency=0,
                delay_milliseconds=0)
            try:await task_projection_cache.mark_pending(owner_id,task_id,generation)
            except TaskProjectionCacheUnavailable:
                return JSONResponse({"detail":"task_projection_temporarily_unavailable"},status_code=503,
                    headers={"Retry-After":"2"})
            return JSONResponse({"task_id":task_id,"status":"PROJECTION_PENDING",
                "generation":generation,"retry_after_ms":1000},status_code=202,
                headers={"Retry-After":"1","X-Task-Poll-After-Ms":"1000"})
        owner_id = await require_task(task_id, request)
        return await internal_task_view(store, task_id, owner_id, settings.turn_priority_levels,
                                        include_result=True)

    @app.get("/api/tasks/{task_id}/result")
    @app.get("/internal/v1/tasks/{task_id}/result")
    async def get_internal_task_result(task_id: str, request: Request):
        owner_id = await require_task(task_id, request)
        value=await internal_task_view(store,task_id,owner_id,settings.turn_priority_levels,
            include_result=True)
        if value["status"] not in {"SUCCEEDED","FAILED","CANCELLED"}:
            raise HTTPException(409,"task_not_terminal")
        return value.get("result",{"text":"","artifacts":[]})

    @app.get("/api/tasks/{task_id}/execution-graph")
    @app.get("/internal/v1/tasks/{task_id}/execution-graph")
    async def internal_task_execution_graph(task_id:str,request:Request,cursor:str="",
                                            include_history:bool=False,history_before:str=""):
        owner_id=await require_task(task_id,request)
        try:return await execution_graph.snapshot(task_id,owner_id,cursor=cursor,
            include_history=include_history,history_before=history_before)
        except KeyError:raise HTTPException(404,"task_not_found")

    @app.get("/api/tasks/{task_id}/jobs/{job_id}/activities")
    @app.get("/internal/v1/tasks/{task_id}/jobs/{job_id}/activities")
    async def internal_task_job_activities(task_id:str,job_id:str,request:Request,
                                           after:int=0,limit:int=500):
        owner_id=await require_task(task_id,request)
        job=await store.get_job_for_owner(job_id,owner_id)
        if not job or job.thread_id!=task_id:raise HTTPException(404,"task_job_not_found")
        return await store.list_job_display_activities(job_id,max(0,after),min(max(limit,1),500))

    @app.post("/api/tasks/{task_id}/cancel", status_code=202)
    @app.post("/internal/v1/tasks/{task_id}/cancel", status_code=202)
    async def cancel_internal_task(task_id: str, request: Request):
        owner_id = await require_task(task_id, request)
        current = await internal_task_view(store, task_id, owner_id, settings.turn_priority_levels)
        if current["status"] in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            return {"accepted": True}
        await store.request_internal_task_cancel(task_id)
        await store.stop_all_jobs(task_id, owner_id)
        for turn in await store.list_turns(task_id, owner_id):
            if turn.state not in TERMINAL:
                await cancel_active_turn(turn.id)
        for job in await store.list_media_jobs(task_id, owner_id):
            # A non-cancellable provider keeps its identity. The task stays
            # CANCELLING until the outstanding work reaches a terminal state.
            if (job.execution_mode == "async" and job.cancellation_mode == "supported"
                    and job.status not in {"succeeded", "failed", "cancelled", "unknown"}):
                await store.request_media_cancel(job.id, owner_id)
        return {"accepted": True}

    @app.delete("/api/tasks/{task_id}", status_code=202)
    @app.delete("/internal/v1/tasks/{task_id}", status_code=202)
    async def delete_internal_task(task_id: str, request: Request):
        owner_id = await require_task(task_id, request)
        value = await internal_task_view(store, task_id, owner_id, settings.turn_priority_levels)
        if value["status"] not in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            raise HTTPException(409, "task_not_terminal")
        try:
            for project in await store.list_site_projects(task_id, owner_id):
                if project.status == "active":
                    await store.unpublish_site(project.id, owner_id)
            await store.relay_pending()
            result = await broker.delete_thread(task_id, owner_id)
            if task_projection_cache:
                try:await task_projection_cache.delete(owner_id,task_id)
                except TaskProjectionCacheUnavailable:pass
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc, "task_cleanup_pending")) from exc
        return {"operation_id": result.operation_id, "state": result.state}

    @app.post("/api/tasks/{task_id}/pause", status_code=202)
    @app.post("/internal/v1/tasks/{task_id}/pause", status_code=202)
    async def pause_internal_task(task_id: str, request: Request):
        owner_id = await require_task(task_id, request)
        if (await store.get_internal_task(task_id, owner_id)).execution_kind == "operation":
            raise HTTPException(409, "task_pause_not_available")
        value = await internal_task_view(store, task_id, owner_id, settings.turn_priority_levels)
        if value["status"] not in {"QUEUED", "RUNNING", "PAUSING", "PAUSED"}:
            raise HTTPException(409, "task_pause_not_available")
        try:
            await broker.pause_thread(task_id, owner_id)
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc, "task_conflict")) from exc
        return {"accepted": True}

    @app.post("/api/tasks/{task_id}/resume", status_code=202)
    @app.post("/internal/v1/tasks/{task_id}/resume", status_code=202)
    async def resume_internal_task(task_id: str, value: InternalTaskResume, request: Request):
        owner_id = await require_task(task_id, request)
        task = await store.get_internal_task(task_id, owner_id)
        if task.cancel_requested_at:
            raise HTTPException(409, "task_resume_not_available")
        key = f"task-resume-{task_id}-{value.pause_generation}"
        turns = await store.list_turns(task_id, owner_id)
        if any(turn.idempotency_key == key for turn in turns):
            return {"accepted": True}
        control = await store.get_thread_control(task_id, owner_id)
        if (control.generation != value.pause_generation or control.degraded
                or (control.state.value != "PAUSED" and not control.detail.get("resume_context_required"))):
            raise HTTPException(409, "task_resume_not_available")
        primary = next((row for row in await store.list_pause_participants(task_id, control.generation)
                        if row.kind == "primary_harness"), None)
        source = next((turn for turn in turns if primary and turn.id == primary.participant_id), None)
        if not source or source.state != TurnState.PAUSED or (source.runtime_execution_id and not primary.checkpoint_ref):
            raise HTTPException(409, "task_resume_checkpoint_unavailable")
        try:
            await store.resume_thread(task_id, owner_id)
            await broker.submit(task_id, TurnCreate(
                message="继续完成本任务的原始请求。" if source.runtime_execution_id else source.message,
                attachments=[] if source.runtime_execution_id else source.attachments,
                idempotency_key=key, delivery_mode="queue"),
                network_access=source.network_access, internal=bool(source.runtime_execution_id),
                account_owner=account_owner(request), browser_owner=getattr(request.state, "browser_owner_id", ""))
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc, "task_conflict")) from exc
        return {"accepted": True}

    @app.post("/api/tasks/{task_id}/actions/{action_id}/respond", status_code=202)
    @app.post("/internal/v1/tasks/{task_id}/actions/{action_id}/respond", status_code=202)
    async def respond_internal_task(task_id: str, action_id: str, value: InternalTaskDecision, request: Request):
        owner_id = await require_task(task_id, request)
        task = await store.get_internal_task(task_id, owner_id)
        if task.cancel_requested_at:
            raise HTTPException(409, "task_action_not_pending")
        actions = await task_actions(store, task_id, owner_id, include_completed=True)
        action = next((action for action in actions if action["action_id"] == action_id), None)
        if action is None:
            raise HTTPException(404, "task_action_not_found")
        if action["version"] != value.version:
            raise HTTPException(409, "task_action_version_changed")
        if value.action not in action["decisions"]:
            raise HTTPException(422, "task_action_decision_invalid")
        if action["kind"] == "interaction":
            try:
                await broker.respond_interaction(action_id, owner_id, value)
            except RuntimeError as exc:
                if str(exc) == "interaction_response_in_progress":
                    current = next((item for item in await store.list_interactions(task_id, owner_id)
                                    if item.id == action_id), None)
                    expected = {"action": value.action, "answers": value.answers}
                    if current and current.response_key == value.idempotency_key and current.response == expected:
                        return {"accepted": True}
                raise HTTPException(409, public_exception_code(exc, "task_conflict")) from exc
            except ValueError as exc:
                raise HTTPException(422, public_exception_code(exc, "task_request_invalid")) from exc
        else:
            accepted = {"confirmed", "deployed"} if value.action == "approve" else {"cancelled", "rejected"}
            if action["status"] in accepted:
                return {"accepted": True}
            if action["status"] != "awaiting_confirmation":
                raise HTTPException(409, "task_action_not_pending")
            request.state.confirmation_version = value.version
            handlers = {"media": (confirm_media_draft, cancel_media_draft),
                        "site": (confirm_site_draft, cancel_site_draft),
                        "jobs": (confirm_job_group_draft, reject_job_group_draft)}
            if action["kind"] == "media_batch":
                await (confirm_media_batch if value.action == "approve" else cancel_media_batch)(
                    action["turn_id"], request)
            else:
                approve, reject = handlers[action["kind"]]
                await (approve if value.action == "approve" else reject)(action_id, request)
            await store.mark_internal_task_projection(task_id,urgency=0,delay_milliseconds=0)
        return {"accepted": True}

    @app.get("/api/tasks/{task_id}/actions/{action_id}")
    @app.get("/internal/v1/tasks/{task_id}/actions/{action_id}")
    async def internal_task_action_detail(task_id:str,action_id:str,version:str,request:Request):
        owner_id=await require_task(task_id,request)
        try:value=await task_action_detail(store,task_id,owner_id,action_id,version)
        except KeyError:raise HTTPException(404,"task_action_not_found")
        except RuntimeError:raise HTTPException(409,"task_action_version_changed")
        encoded=json.dumps(value,ensure_ascii=False,separators=(",",":"),default=str).encode()
        if len(encoded)>settings.task_action_detail_max_bytes:
            raise HTTPException(413,"task_action_detail_too_large")
        return value

    async def resolve_internal_task_artifact(task_id,artifact_id,owner_id):
        value=await store.get_artifact_for_owner(artifact_id,owner_id)
        if value is not None:
            turns=await store.list_turns(task_id,owner_id)
            if any(turn.id==value.turn_id for turn in turns):
                return value,Path(value.path).name
        for job in await store.list_jobs_for_thread(task_id):
            artifact=next((file for file in await store.list_job_artifacts(job.id)
                           if file.artifact_id==artifact_id),None)
            if artifact:return artifact,artifact.filename
        return None,""

    @app.get("/api/tasks/{task_id}/artifacts/{artifact_id}/preview")
    @app.get("/internal/v1/tasks/{task_id}/artifacts/{artifact_id}/preview")
    async def preview_internal_task_artifact(task_id:str,artifact_id:str,request:Request):
        owner_id=await require_task(task_id,request)
        value,filename=await resolve_internal_task_artifact(task_id,artifact_id,owner_id)
        if value is None:raise HTTPException(404,"artifact_not_found")
        if not is_presentation(filename,value.mime):
            raise HTTPException(415,"artifact_preview_not_supported")
        data=await asyncio.to_thread(objects.get,value.object_ref,maximum=settings.max_artifact_bytes)
        if len(data)!=value.size or hashlib.sha256(data).hexdigest()!=value.sha256:
            raise HTTPException(503,"artifact_temporarily_unavailable")
        try:pdf=await asyncio.to_thread(presentation_pdf,data,filename=filename,mime=value.mime,
            digest=value.sha256,cache_root=settings.data_root/"preview-cache",
            maximum=settings.max_artifact_bytes)
        except (ValueError,RuntimeError,OSError) as exc:
            raise HTTPException(503 if isinstance(exc,OSError) else 422,
                "artifact_preview_unavailable") from exc
        return Response(pdf,media_type="application/pdf",headers={
            "Content-Disposition":content_disposition(Path(filename).stem+".pdf",inline=True),
            "Content-Security-Policy":"sandbox; default-src 'none'",
            "Cache-Control":"private, max-age=3600"})

    @app.get("/api/tasks/{task_id}/artifacts/{artifact_id}")
    @app.get("/internal/v1/tasks/{task_id}/artifacts/{artifact_id}")
    async def get_internal_task_artifact(task_id: str, artifact_id: str, request: Request):
        owner_id = await require_task(task_id, request)
        value,filename=await resolve_internal_task_artifact(task_id,artifact_id,owner_id)
        if value is None:raise HTTPException(404,"artifact_not_found")
        return await immutable_object_response(value, maximum=settings.max_artifact_bytes,
            request=request, filename=filename, inline=request.headers.get("sec-fetch-dest") in {"image","audio","video"})

    return app
