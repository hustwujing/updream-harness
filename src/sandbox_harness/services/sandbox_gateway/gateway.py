from __future__ import annotations

from sandbox_harness.common.catalog.reference_import import import_catalog, import_group, prepare_import, prepare_research
from sandbox_harness.common.catalog.reference_client import VideoQuery, ClipSelection, ResearchQuery, MemberSelection, ReferenceClient, ReferenceQuery, ReferenceSelection, ReferenceUnavailable
from sandbox_harness.common.configuration.resources import resource_path
from sandbox_harness.common.contracts.public_errors import public_job_view, public_cleanup
from sandbox_harness.common.contracts.errors import public_exception_code
from sandbox_harness.services.sandbox_gateway.input_estimate import InputCalibration
from sandbox_harness.services.sandbox_gateway.model_transport import MODEL_LIMITS, ModelTransportTiming

import asyncio
import base64
from collections import defaultdict, OrderedDict
from contextlib import asynccontextmanager, suppress
from datetime import timedelta
import os
import socket
import time
import json
import hashlib
import logging
import math
import re
import struct
from tempfile import NamedTemporaryFile
from pathlib import Path
from urllib.parse import quote
from pydantic import ValidationError

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from redis.asyncio import Redis
import uvicorn

from sandbox_harness.common.observability.observability import (configure, RequestLoggingMiddleware, event, enrich, add_link, telemetry, operation, carrier, export_headers)
from sandbox_harness.common.observability.http import (observed_async_client)
from sandbox_harness.common.security.capability import (CapabilityCodec)
from sandbox_harness.common.security.grants import (GrantAuthority)
from sandbox_harness.common.artifacts.artifact_gateway import (ArtifactEmission, ArtifactGateway)
from sandbox_harness.common.contracts.job_contracts import (OutputDisposition)
from sandbox_harness.common.catalog.job_catalog import (JobCatalog)
from sandbox_harness.common.jobs.job_coordinator import (JobCoordinator, JobGroupDraftUpdate)
from sandbox_harness.common.contracts.job_contracts import (JobGroupCreate)
from sandbox_harness.common.catalog.profiles import ChildNetworkDenied, NoCompatibleRuntime, ProfileResolver
from sandbox_harness.common.sandbox.sandbox_factory import (release_provider)
from sandbox_harness.common.catalog.catalog import (HarnessCatalog, REFERENCE_BINDING_RULE)
from sandbox_harness.common.catalog.execution_readiness import (ExecutionReadiness)
from sandbox_harness.common.jobs.review import (ReviewSubmission, ReviewerCoordinator)
from sandbox_harness.common.configuration.config import (Settings, load_settings, validate_service_settings)
from sandbox_harness.common.storage.directories import (ensure_private_directory)
from sandbox_harness.common.configuration.databases import (DatabaseSettings)
from sandbox_harness.common.contracts.domain import (Harness, MediaDraftCreate, now)
from sandbox_harness.common.models.model_routes import (ModelRoutes)
from sandbox_harness.common.models.model_activity import (ModelActivity, OutputProbe)
from sandbox_harness.common.models.model_errors import request_reference
from sandbox_harness.common.events.stream_timing import record_stage
from sandbox_harness.common.catalog.media_catalog import (MediaCatalog)
from sandbox_harness.common.catalog.media_references import (resolve_media_references)
from sandbox_harness.common.providers.contracts import ReferenceVideoDimensions, ReferenceVideoTooLong
from sandbox_harness.common.catalog.provider_preflight import (ProviderPreflight, ProviderPreflightError, validate_downstream)
from sandbox_harness.common.storage.objects import (object_store)
from sandbox_harness.common.sites.site_bundle import (MAX_SITE_ARCHIVE_BYTES, normalize_site_slug, stage_site_archive)
from sandbox_harness.common.db.core import (CoreRepository)
from sandbox_harness.common.db.gateway_repositories import (GatewayRepositories)
from sandbox_harness.common.db.media_repository import (MediaRepository)
from sandbox_harness.common.db.site_repository import (SiteRepository)
from sandbox_harness.services.sandbox_gateway.public_proxy import (DestinationPolicy, start_proxy)


logger = logging.getLogger(__name__)


HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length"}


def requested_project_file_range(value:str,size:int)->tuple[int,int]|None:
    if not value:return None
    match=re.fullmatch(r"bytes=(\d+)-(\d*)",value.strip())
    if not match or size<=0:raise ValueError("project_file_range_invalid")
    start=int(match.group(1));end=int(match.group(2)) if match.group(2) else size-1
    if start<0 or start>=size or end<start or end>=size:
        raise ValueError("project_file_range_invalid")
    return start,end


def fallback_rate_count(state: OrderedDict, nonce: str, window: int, capacity: int) -> int:
    for key,(stored_window,_) in list(state.items()):
        if stored_window!=window:state.pop(key,None)
    previous=state.pop(nonce,None)
    if previous is None and len(state)>=capacity:state.popitem(last=False)
    count=(previous[1]+1) if previous and previous[0]==window else 1
    state[nonce]=(window,count)
    return count


async def forward_sandbox_metrics(settings: Settings, data: bytes) -> bytes:
    endpoint=os.getenv('OTEL_EXPORTER_OTLP_METRICS_ENDPOINT','')
    if not endpoint:
        base=os.getenv('OTEL_EXPORTER_OTLP_ENDPOINT','').rstrip('/')
        endpoint=base+'/v1/metrics' if base else ''
    if not endpoint:raise RuntimeError('sandbox_metrics_export_unconfigured')
    headers={**export_headers(),'Content-Type':'application/x-protobuf'}
    async with httpx.AsyncClient(timeout=settings.log_otlp_timeout_seconds,
            trust_env=False) as client:
        response=await client.post(endpoint,headers=headers,content=data)
        response.raise_for_status()
        return response.content


def job_validation_error(exc: ValueError) -> JSONResponse:
    if isinstance(exc, (ReferenceVideoDimensions, ReferenceVideoTooLong)):
        return JSONResponse({"detail": exc.detail}, status_code=422)
    if isinstance(exc, NoCompatibleRuntime):
        code = "job_incompatible_runtime_requirements"
    elif isinstance(exc, ChildNetworkDenied):
        code = "job_child_network_denied"
    else:
        code = public_exception_code(exc, "request_invalid")
    hints = {
        "job_child_network_denied":
            "The child cannot access the requested origin. Do not retry with other network settings. "
            "Obtain the authorized source in the Primary and provide it through frozen inputs or "
            "a small non-secret inline excerpt. Keep dependent work in the Primary if necessary.",
        "job_incompatible_runtime_requirements":
            "No single sandbox supports the selected skills and dependencies together. "
            "Check compatible_skill_sets in sandbox-job catalog. Select only the skills each child "
            "requires, or split independent work into separate jobs. For dependent stages, "
            "finish and verify the first output before passing it to the next stage. "
            "Do not retry unchanged.",
        "job_adapter_must_match_descriptor_id":
            "For provider and operation jobs, omit adapter or copy descriptor_id exactly. "
            "Use the job_template from sandbox-job catalog.",
        "provider_preflight_invalid_reference_bindings_mismatch":
            REFERENCE_BINDING_RULE,
    }
    body = {"detail": code}
    if code in hints:
        body["hint"] = hints[code]
    return JSONResponse(body, status_code=422)


def validation_detail(error: ValidationError) -> dict:
    return {"code": "invalid_media_draft", "errors": [{
        "path": ".".join(str(item) for item in value.get("loc", ())),
        "message": value.get("msg", "Invalid value"),
    } for value in error.errors(include_url=False, include_context=False, include_input=False)[:12]]}

class ModelUpstreamIdleTimeout(TimeoutError):
    pass


async def bounded_request_body(request: Request, maximum: int, idle_timeout: float,
                               total_timeout: float) -> bytes:
    raw_length = request.headers.get("content-length")
    if raw_length is not None:
        try:length=int(raw_length)
        except ValueError as exc:raise HTTPException(400,"request_content_length_invalid") from exc
        if length < 0:raise HTTPException(400,"request_content_length_invalid")
        if length > maximum:raise HTTPException(413,"request_too_large")
    body=bytearray();iterator=request.stream().__aiter__()
    try:
        async with asyncio.timeout(total_timeout):
            while True:
                try:chunk=await asyncio.wait_for(iterator.__anext__(),timeout=idle_timeout)
                except StopAsyncIteration:break
                if len(body)+len(chunk)>maximum:raise HTTPException(413,"request_too_large")
                body.extend(chunk)
    except TimeoutError as exc:
        raise HTTPException(408,"request_body_timeout") from exc
    if raw_length is not None and len(body)!=length:raise HTTPException(400,"request_size_mismatch")
    request._body=bytes(body)
    return request._body


def token_from(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return request.headers.get("x-api-key") or request.headers.get("anthropic-api-key") or ""


def upstream_suffix(route: str, prefix: str) -> str:
    suffix = route[len(prefix):] or "/"
    if suffix == "/v1" or suffix.startswith("/v1/"):
        suffix = suffix[3:] or "/"
    return suffix


MODEL_ENDPOINTS={
    Harness.CODEX:{"/responses":"generation","/responses/compact":"compaction"},
    Harness.CLAUDE:{"/messages":"generation","/messages/count_tokens":"token_count"},
    Harness.DEEPSEEK:{"/messages":"generation","/messages/count_tokens":"token_count"},
}


def model_endpoint_kind(harness:Harness|str,suffix:str)->str|None:
    try:value=harness if isinstance(harness,Harness) else Harness(str(harness))
    except ValueError:return None
    normalized=suffix.rstrip("/") or "/"
    return MODEL_ENDPOINTS[value].get(normalized)


ADAPTIVE_ONLY_CLAUDE_MODELS={
    "claude-fable-5","claude-fable-5-1","claude-haiku-5-5","claude-opus-4-7",
    "claude-opus-4-8","claude-opus-5","claude-opus-5-5","claude-sonnet-5-5",
}


def normalize_model_request(payload:dict,*,harness:Harness|str,model:str,suffix:str)->dict:
    value=dict(payload)
    harness_id=harness.value if isinstance(harness,Harness) else str(harness)
    model_id=model.rsplit("/",1)[-1]
    thinking=value.get("thinking")
    if (harness_id!="claude" or suffix.rstrip("/")!="/messages"
            or model_id not in ADAPTIVE_ONLY_CLAUDE_MODELS
            or not isinstance(thinking,dict) or thinking.get("type")=="adaptive"):
        return value
    budget=thinking.get("budget_tokens")
    effort=("high" if not isinstance(budget,int) else "low" if budget<=4096
        else "medium" if budget<=16384 else "high" if budget<=65536 else "max")
    output_config=dict(value.get("output_config") or {})
    output_config.setdefault("effort",effort)
    value["thinking"]={"type":"adaptive"}
    value["output_config"]=output_config
    return value


def _image_dimensions(data:bytes,mime:str)->tuple[int,int] | None:
    if mime=='image/png' and len(data)>=24 and data.startswith(b'\x89PNG\r\n\x1a\n'):
        return struct.unpack('>II',data[16:24])
    if mime=='image/gif' and len(data)>=10 and data[:6] in {b'GIF87a',b'GIF89a'}:
        return struct.unpack('<HH',data[6:10])
    if mime=='image/webp' and len(data)>=30 and data[:4]==b'RIFF' and data[8:12]==b'WEBP':
        if data[12:16]==b'VP8X':
            return (1+int.from_bytes(data[24:27],'little'),
                1+int.from_bytes(data[27:30],'little'))
    if mime in {'image/jpeg','image/jpg'} and data.startswith(b'\xff\xd8'):
        offset=2
        while offset+9<=len(data):
            if data[offset]!=0xff:offset+=1;continue
            marker=data[offset+1];offset+=2
            if marker in {0xd8,0xd9} or 0xd0<=marker<=0xd7:continue
            if offset+2>len(data):break
            length=int.from_bytes(data[offset:offset+2],'big')
            if length<2 or offset+length>len(data):break
            if marker in {0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf} and length>=7:
                return (int.from_bytes(data[offset+5:offset+7],'big'),
                    int.from_bytes(data[offset+3:offset+5],'big'))
            offset+=length
    return None


def _visual_token_estimate(data:bytes,mime:str)->int:
    dimensions=_image_dimensions(data,mime)
    if not dimensions:return 16_384
    width,height=dimensions
    if width<1 or height<1 or width>100_000 or height>100_000:return 16_384
    tiles=math.ceil(min(width,8192)/512)*math.ceil(min(height,8192)/512)
    return min(65_536,max(2_048,tiles*1_024))


def estimate_model_input_tokens(payload:dict,raw_size:int,*,breakdown:dict|None=None)->int:
    """Conservative transport-independent estimate for model input preflight."""
    visited=0
    totals=dict.fromkeys(("instruction_estimate","tool_schema_estimate","tool_output_estimate",
                          "visual_input_estimate","conversation_estimate"),0)
    def charge(bucket,amount):
        totals[bucket]+=amount
        return amount
    def text_tokens(value:str)->int:return max(1,math.ceil(len(value.encode())/3))
    def walk(value,key:str='',depth:int=0,bucket='conversation_estimate')->int:
        nonlocal visited
        visited+=1
        if depth>64 or visited>100_000:raise ValueError('model_input_structure_too_complex')
        if value is None:return 1
        if isinstance(value,bool):return 1
        if isinstance(value,(int,float)):return text_tokens(str(value))
        if isinstance(value,str):
            if value.startswith('data:'):
                header,separator,encoded=value.partition(',')
                if not separator or ';base64' not in header:raise ValueError('model_data_uri_invalid')
                mime=header[5:].split(';',1)[0].lower()
                try:data=base64.b64decode(encoded,validate=True)
                except Exception as exc:raise ValueError('model_data_uri_invalid') from exc
                return (charge("visual_input_estimate",_visual_token_estimate(data,mime))
                    if mime.startswith("image/") else charge(bucket,max(1,math.ceil(len(data)/3))))
            if key in {'image_url','url'} and value.startswith(('http://','https://','file://')):
                return charge("visual_input_estimate",8_192)
            return charge(bucket,text_tokens(value))
        if isinstance(value,list):return 2+sum(walk(item,depth=depth+1,bucket=bucket) for item in value)
        if isinstance(value,dict):
            if bucket=="conversation_estimate":
                if value.get("role") in ("system","developer"):
                    bucket="instruction_estimate"
                elif value.get("role")=="tool" or value.get("type") in ("tool_result","function_call_output","custom_tool_call_output"):
                    bucket="tool_output_estimate"
            media_type=str(value.get('media_type') or '').lower()
            if (value.get('type')=='base64' and media_type.startswith('image/')
                    and isinstance(value.get('data'),str)):
                try:data=base64.b64decode(value['data'],validate=True)
                except Exception as exc:raise ValueError('model_data_uri_invalid') from exc
                return charge("visual_input_estimate",_visual_token_estimate(data,media_type))+8
            total=2
            for name,item in value.items():
                target=bucket
                if depth==0 and name in ("instructions","system"):target="instruction_estimate"
                if depth==0 and name in ("tools","functions"):target="tool_schema_estimate"
                total+=text_tokens(str(name))+walk(item,str(name),depth+1,target)
            return total
        raise ValueError('model_input_value_invalid')
    try:estimate=walk(payload)+512
    except (ValueError,TypeError,OverflowError):
        if breakdown is not None:
            breakdown.clear()
            breakdown["context_meter_valid"]=False
        return max(1,raw_size)
    if breakdown is not None:
        breakdown.clear()
        breakdown.update(totals,context_meter_valid=True)
    return max(1,min(max(1,raw_size),estimate))


def enforce_model_output_budget(payload: dict, suffix: str, remaining: int,
                                input_token_ceiling: int = 0, *, default_output: int = 8192) -> int:
    field = "max_output_tokens" if suffix.rstrip("/") == "/responses" else "max_tokens"
    # The caller already subtracted estimated input from this limit.
    available=remaining
    if available<1:raise HTTPException(400,"model_token_budget_exhausted")
    value = payload.get(field)
    if value is None:
        value = min(default_output, available)
        payload[field] = value
    if not isinstance(value,int) or isinstance(value,bool) or value < 1:
        raise HTTPException(422,"model_output_token_limit_invalid")
    if value > available:
        raise HTTPException(400,"model_token_budget_exhausted")
    return value


def model_token_reservation(payload:dict,suffix:str,kind:str,remaining:int,
                            input_token_ceiling:int, *, unspent:int|None=None,
                            default_output:int=8192)->int:
    if kind=="token_count":return 0
    estimate=max(0,input_token_ceiling)
    ceiling=(remaining if unspent is None else unspent)-estimate
    if ceiling<1:raise HTTPException(400,"model_token_budget_exhausted")
    available=remaining-estimate
    if kind=="generation":
        field = "max_output_tokens" if suffix.rstrip("/") == "/responses" else "max_tokens"
        # Only implicit limits may shrink to fit the currently available budget.
        limit = available if payload.get(field) is None and available > 0 else ceiling
        output = enforce_model_output_budget(payload,suffix,limit,input_token_ceiling,
                                             default_output=default_output)
    else:
        # Standalone compaction does not accept a generation output limit.
        output = min(8192, max(1, available))
    if output > available:raise HTTPException(429,"model_token_budget_busy")
    return estimate+output


async def send_with_start_timeout(client, request, timeout_seconds: float):
    try:
        return await asyncio.wait_for(client.send(request, stream=True), timeout=timeout_seconds)
    except TimeoutError as exc:
        raise HTTPException(504, "Model upstream did not start responding before the timeout") from exc


def _calibrated_input(harness, ticket, breakdown, full):
    if not ticket or not ticket.matched or not breakdown.get("context_meter_valid"):
        return full
    candidate = ticket.candidate
    if harness == Harness.CODEX:
        # Image accounting may change even on the same prefix. Keep one visual
        # estimate as headroom and ignore savings within the calibration margin.
        candidate += breakdown["visual_input_estimate"]
        if candidate * 105 >= full * 100:
            return full
    return min(full, candidate)


def _claude_budget_exhausted():
    # Claude Code retries generic 400s even with x-should-retry=false.
    code = "model_token_budget_exhausted"
    return JSONResponse({"type": "error", "detail": code,
                         "error": {"type": "billing_error", "message": code}},
                        status_code=400, headers={"x-should-retry": "false"})


async def _late_model_receipt(response, settings, harness):
    """Consume only a bounded terminal receipt from the original timed-out call."""
    if response.status_code != 200:
        return None
    stream = "text/event-stream" in response.headers.get("content-type", "")
    probe = OutputProbe()
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > 1024 * 1024:
            return None
        probe.feed(chunk)
        if probe.failed or probe.json_overflow or probe.discard_line:
            return None
        if stream and probe.completed:
            break
    probe.finish()
    if harness == Harness.CODEX:
        # An earlier partial usage event must never supply missing terminal counts.
        receipt = probe.completed_usage
        if probe.failed or receipt is None:
            return None
        return receipt.budget_charge(settings.model_cache_read_budget_percent,
                                     settings.model_cache_write_budget_percent)
    if (probe.failed or (stream and not (probe.completed and probe.messages_output_reported))
            or probe.input_tokens is None
            or probe.output_tokens is None or probe.input_tokens <= 0):
        return None
    return probe.token_usage.budget_charge(settings.model_cache_read_budget_percent,
                                           settings.model_cache_write_budget_percent)


async def _send_model(client, upstream, settings, deadline, timing, pending, store, claims, request_id):
    """Transfer an already dispatched request to bounded receipt collection on timeout."""
    loop = asyncio.get_running_loop()
    start = settings.gateway_model_start_timeout_seconds
    late_deadline = min(deadline, loop.time() + start + 15)
    future = loop.create_future()

    async def send():
        response = None
        try:
            async with asyncio.timeout_at(late_deadline):
                response = await send_with_start_timeout(client, upstream, late_deadline - loop.time())
                if not future.done():
                    future.set_result(response)
                    response = None
                    return
                await store.authorize_capability(claims, "check")
                usage = await _late_model_receipt(response, settings, claims.harness)
                if usage is not None:
                    await store.finalize_model_tokens(request_id, usage)
        except Exception as exc:
            if not future.done():
                future.set_exception(exc)
            else:
                event("model.receipt.unconfirmed", level=logging.WARNING, model_request_id=request_id)
        finally:
            if response is not None:
                await response.aclose()
            if not future.done():
                future.cancel()

    task = asyncio.create_task(send())
    def done(completed):
        group = pending.get(claims.nonce)
        if group is not None:
            group.discard(completed)
            if not group:
                pending.pop(claims.nonce, None)
        if not completed.cancelled():
            completed.exception()
    task.add_done_callback(done)
    try:
        return await asyncio.wait_for(future, start)
    except TimeoutError as exc:
        if timing.sending is not None and not task.done():
            pending[claims.nonce].add(task)
        else:
            task.cancel()
        raise HTTPException(504, "model_start_timeout") from exc
    except BaseException:
        task.cancel()
        if future.done() and not future.cancelled() and future.exception() is None:
            await future.result().aclose()
        raise


async def bytes_with_idle_timeout(response, timeout_seconds: float):
    iterator = response.aiter_bytes().__aiter__()
    while True:
        try:
            yield await asyncio.wait_for(iterator.__anext__(), timeout=timeout_seconds)
        except StopAsyncIteration:
            return
        except TimeoutError as exc:
            raise ModelUpstreamIdleTimeout("model_upstream_idle_timeout") from exc


def gateway_repositories(settings):
    try:
        databases=DatabaseSettings().for_service("sandbox-gateway")
    except ValueError:
        if settings.backend!="fake":raise
        databases={"core":settings.database_url,
            "media":"sqlite+aiosqlite:///"+str(settings.data_root/"gateway-media.db"),
            "sites":"sqlite+aiosqlite:///"+str(settings.data_root/"gateway-sites.db")}
    return GatewayRepositories(
        CoreRepository(databases["core"],settings.redis_url,settings.redis_prefix,
            namespace=settings.namespace,**settings.handoff_options),
        MediaRepository(databases["media"],**settings.handoff_options),
        SiteRepository(databases["sites"],**settings.handoff_options))


async def close_local_streams(nonces, active, tunnels):
    tasks=[]
    responses=[]
    for nonce in nonces:
        tasks.extend(tunnels.pop(nonce,()))
        responses.extend(active.pop(nonce,()))
    for task in tasks:
        task.cancel()
    if tasks or responses:
        await asyncio.gather(*tasks,*(response.aclose() for response in responses),
            return_exceptions=True)
    return len(tasks)+len(responses)


async def reconcile_streams(store,active,tunnels):
    # The owner of a stream may differ from the replica receiving revoke.
    keys=set(active)|set(tunnels)
    if not keys:return 0
    try:
        async with asyncio.timeout(2):
            invalid=await store.invalid_stream_capabilities(keys)
    except Exception:
        event("gateway.stream.authority_unavailable",level=logging.WARNING,count=len(keys))
        invalid=keys
    return await close_local_streams(invalid,active,tunnels)


async def watch_streams(store,active,tunnels):
    while True:
        await asyncio.sleep(1)
        closed=await reconcile_streams(store,active,tunnels)
        if closed:event("gateway.stream.closed",count=closed)


def create_gateway(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    validate_service_settings(settings)
    references=ReferenceClient.configured("gateway")
    public_policy = DestinationPolicy(settings.public_proxy_allowlist, settings.public_proxy_denylist)
    unrestricted_public_policy = DestinationPolicy([], settings.public_proxy_denylist)
    codec = CapabilityCodec.from_settings(settings)
    grant_authority = GrantAuthority.from_settings(settings)
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    active: dict[str, set[httpx.Response]] = defaultdict(set)
    revocable_tasks: dict[str, set[asyncio.Task]] = defaultdict(set)
    timing_finalizers: set[asyncio.Task] = set()
    clients: dict[str, httpx.AsyncClient] = {}
    calibration = InputCalibration()
    calibrated_routes = frozenset(settings.model_input_calibration_routes)
    telemetry_fallback: OrderedDict[str, tuple[int,int]] = OrderedDict()
    model_routes = ModelRoutes(settings)
    activity_store = gateway_repositories(settings)
    job_catalog_raw = settings.job_catalog_path.read_text()
    job_catalog = JobCatalog.from_json(job_catalog_raw,
        expected_digest=(settings.job_catalog_digest or hashlib.sha256(job_catalog_raw.encode()).hexdigest()))
    profile_raw=settings.profile_catalog_path.read_text()
    skill_manifest=json.loads(resource_path('runtime/skills/manifest.json').read_text())
    profile_resolver=ProfileResolver.from_json(profile_raw,
        expected_digest=(settings.profile_catalog_digest or hashlib.sha256(profile_raw.encode()).hexdigest()),
        skill_manifest=skill_manifest,
        provider=release_provider(settings.backend))
    objects = object_store(settings)
    artifact_gateway = ArtifactGateway(activity_store, objects,
        settings.data_root / "tmp" / "job-artifacts", maximum_bytes=settings.max_artifact_bytes)
    media_catalog = MediaCatalog(settings.media_catalog_json,
        ark_assets_configured=bool(settings.ark_access_key and settings.ark_secret_key
            and settings.ark_asset_group_id and settings.ark_project_name),
        tripo_configured=bool(settings.tripo_api_key))
    readiness=ExecutionReadiness.from_settings(settings,job_catalog)
    provider_preflight=ProviderPreflight(activity_store,objects,media_catalog)
    job_coordinator = JobCoordinator(activity_store, job_catalog, profile_resolver=profile_resolver,
        draft_ttl_seconds=settings.media_draft_ttl_seconds,readiness=readiness,
        provider_preflight=provider_preflight)
    execution_catalog=HarnessCatalog(job_catalog=job_catalog,profile_resolver=profile_resolver)
    reviewer=ReviewerCoordinator(job_coordinator)
    upstreams = {
        "/v1/models/codex": (settings.upstream_codex, os.environ.get("SANDBOX_HARNESS_UPSTREAM_CODEX_KEY", "")),
        "/v1/models/claude": (settings.upstream_claude, os.environ.get("SANDBOX_HARNESS_UPSTREAM_CLAUDE_KEY", "")),
        "/v1/models/deepseek": (settings.upstream_deepseek, os.environ.get("SANDBOX_HARNESS_UPSTREAM_DEEPSEEK_KEY", "")),
        "/v1/providers/image": (settings.upstream_image, os.environ.get("SANDBOX_HARNESS_UPSTREAM_IMAGE_KEY", "")),
        "/v1/providers/video": (settings.upstream_video, os.environ.get("SANDBOX_HARNESS_UPSTREAM_VIDEO_KEY", "")),
        "/v1/providers/audio": (settings.upstream_audio, os.environ.get("SANDBOX_HARNESS_UPSTREAM_AUDIO_KEY", "")),
    }

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            await asyncio.wait_for(redis.ping(),timeout=1)
            app.state.redis_available=True;app.state.redis_last_error=""
        except Exception as exc:
            app.state.redis_available=False;app.state.redis_last_error=type(exc).__name__
            event("gateway.redis.degraded_start",level=logging.WARNING,
                exc=exc)
        await activity_store.initialize()

        async def authorize_public(token: str):
            try:
                claims = codec.verify(token, route="/v1/public-http")
            except ValueError as exc:
                raise ValueError("Invalid proxy capability") from exc
            try:
                await activity_store.authorize_capability(claims,"public")
            except ValueError as exc:
                raise ValueError(str(exc)) from exc
            except Exception as exc:
                raise ValueError("capability_authority_unavailable") from exc
            return claims

        proxy = await start_proxy(settings.gateway_bind_host, settings.gateway_proxy_port, authorize_public,
            connections=revocable_tasks, policy=public_policy, reuse_port=settings.service_instance_count>1,
            policy_selector=lambda claims: unrestricted_public_policy
                if claims.network_access == "public" else public_policy,
            maximum_body=settings.public_proxy_request_max_bytes,
            connect_timeout=settings.public_proxy_connect_timeout_seconds,
            body_idle_timeout=settings.public_proxy_body_idle_timeout_seconds,
            body_total_timeout=settings.public_proxy_body_total_timeout_seconds)
        watcher=asyncio.create_task(watch_streams(activity_store,active,revocable_tasks),
            name="capability-stream-watch")
        try:
            yield
        finally:
            watcher.cancel()
            await asyncio.gather(watcher,return_exceptions=True)
            proxy.close()
            await proxy.wait_closed()
            await close_local_streams(set(revocable_tasks) | set(active), active, revocable_tasks)
            await redis.aclose()
            if timing_finalizers:
                await asyncio.gather(*timing_finalizers, return_exceptions=True)
            await activity_store.close()
            await asyncio.gather(*(client.aclose() for client in clients.values()))

    app = FastAPI(title="Sandbox Capability Gateway", lifespan=lifespan)
    app.add_middleware(RequestLoggingMiddleware,service="gateway")
    app.state.store=activity_store
    app.state.redis=redis
    app.state.telemetry_fallback=telemetry_fallback

    @app.get("/health")
    async def health():
        try:
            await asyncio.wait_for(activity_store.healthcheck(),timeout=1)
            database={"available":True,"error":""}
        except Exception as exc:
            database={"available":False,"error":type(exc).__name__}
        try:
            await asyncio.wait_for(redis.ping(),timeout=1)
            app.state.redis_available=True;app.state.redis_last_error="";telemetry_fallback.clear()
        except Exception as exc:
            app.state.redis_available=False;app.state.redis_last_error=type(exc).__name__
        payload={"status": "ok" if database["available"] and app.state.redis_available else "degraded",
            "ready":database["available"],"database":database,
            "instance":{"index":settings.service_instance_index,"count":settings.service_instance_count},
            "redis":{"available":app.state.redis_available,"required_for_readiness":False,
                "error":app.state.redis_last_error},
            "observability":telemetry().status() if telemetry() else {"enabled":False},
            "public_proxy_policy":{"restricted_mode":"allowlist" if public_policy.allowlist else "public",
                "wj_mode":"public", "allowlist_rules":len(public_policy.allowlist),
                "denylist_rules":len(public_policy.denylist)}}
        return JSONResponse(payload,status_code=200 if database["available"] else 503)

    @app.post("/internal/revoke/{nonce}")
    async def revoke(nonce: str, request: Request):
        if request.headers.get("x-sandbox-harness-control") != settings.gateway_control_key:
            raise HTTPException(403, "Invalid control credential")
        fields={}
        for key in ("turn_id","thread_id","sandbox_id"):
            value=request.headers.get("x-updream-"+key.replace("_","-"),"")
            if re.fullmatch(r"[0-9a-f]{32}|[0-9a-f-]{36}",value):fields[key]=value
        if not hasattr(request.state,"log_context"):request.state.log_context={}
        request.state.log_context.update(fields);enrich(**fields)
        await activity_store.revoke_capability(nonce,
            int(time.time())+settings.capability_ttl_seconds)
        try:
            await redis.set(settings.redis_prefix + "capability:revoked:" + nonce,
                "1",ex=settings.capability_ttl_seconds)
        except Exception as exc:
            event("capability.revocation_cache_failed",level=logging.WARNING,exc=exc)
        closed=await close_local_streams({nonce},active,revocable_tasks)
        event("capability.revoked",count=closed)
        return {"revoked": True}

    @app.post("/v1/telemetry/{signal}")
    async def ingest_telemetry(signal: str, request: Request):
        from sandbox_harness.common.observability.telemetry_ingest import (decode_otlp)
        try:claims=codec.verify(token_from(request),route="/v1/telemetry")
        except ValueError:raise HTTPException(401,"Invalid telemetry capability")
        try:await activity_store.authorize_capability(claims,"check")
        except ValueError:raise HTTPException(401,"Telemetry capability revoked")
        except Exception:raise HTTPException(503,"capability_authority_unavailable")
        key=settings.redis_prefix+"telemetry:rate:"+claims.nonce+":"+str(int(time.time())//60)
        try:
            count=await redis.eval("local n=redis.call('INCR',KEYS[1]);redis.call('EXPIRE',KEYS[1],120);return n",1,key)
            app.state.redis_available=True;app.state.redis_last_error="";telemetry_fallback.clear()
        except Exception as exc:
            app.state.redis_available=False;app.state.redis_last_error=type(exc).__name__
            window=int(time.time())//60
            count=fallback_rate_count(telemetry_fallback,claims.nonce,window,
                settings.gateway_telemetry_fallback_capacity)
            event("telemetry.rate_limit_fallback",level=logging.WARNING,
                exc=exc)
        if count>600:raise HTTPException(429,"Telemetry rate exceeded")
        body=bytearray()
        async for part in request.stream():
            body.extend(part)
            if len(body)>4*1024*1024:raise HTTPException(413,"Telemetry batch too large")
        if request.headers.get("content-encoding") not in (None,"identity"):
            raise HTTPException(415,"Telemetry compression is not supported")
        if signal=='metrics':
            if not settings.runtime_metrics_enabled:
                raise HTTPException(503,'Runtime metrics are disabled')
            from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceResponse
            from sandbox_harness.common.observability.telemetry_ingest import validate_otlp_metrics
            try:validate_otlp_metrics(bytes(body),claims)
            except Exception:raise HTTPException(422,"Invalid telemetry batch")
            try:content=await forward_sandbox_metrics(settings,bytes(body))
            except Exception as exc:
                event('telemetry.metrics.relay_failed',level=logging.WARNING,exc=exc)
                return Response(content=ExportMetricsServiceResponse().SerializeToString(),
                    status_code=503,media_type='application/x-protobuf')
            return Response(content=content or ExportMetricsServiceResponse().SerializeToString(),
                media_type='application/x-protobuf')
        try:rows=decode_otlp(signal,bytes(body),claims)
        except Exception:raise HTTPException(422,"Invalid telemetry batch")
        target=telemetry()
        if target is None:raise HTTPException(503,"Telemetry receiver unavailable")
        rejected=sum(not target.put(kind,row) for kind,row in rows)
        if signal=="logs":
            from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceResponse
            result=ExportLogsServiceResponse()
            if rejected:result.partial_success.rejected_log_records=rejected
        else:
            from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse
            result=ExportTraceServiceResponse()
            if rejected:result.partial_success.rejected_spans=rejected
        if rejected:result.partial_success.error_message="Telemetry queue capacity exceeded"
        return Response(content=result.SerializeToString(),status_code=503 if rows and rejected==len(rows) else 200,media_type="application/x-protobuf")

    async def authorize_runtime_request(request: Request, route: str, *, streaming_body: bool = False):
        try:
            claims = codec.verify(token_from(request), route=route)
        except ValueError as exc:
            raise HTTPException(401, public_exception_code(exc,"invalid_capability"))
        if not hasattr(request.state, "log_context"):
            request.state.log_context = {}
        request.state.log_context.update({"turn_id": claims.turn_id, "thread_id": claims.thread_id,
            "sandbox_id": claims.sandbox_id, "model": claims.model, "harness": claims.harness})
        enrich(**request.state.log_context); add_link(claims.traceparent)
        try:
            security = await activity_store.authorize_capability(claims,"request")
        except ValueError as exc:
            code=str(exc)
            if code in {"capability_revoked","capability_expired"}:
                raise HTTPException(401,code)
            if code in {"capability_request_limit","capability_public_request_limit"}:
                raise HTTPException(429,code)
            raise HTTPException(403,code)
        except Exception as exc:
            raise HTTPException(503,"capability_authority_unavailable") from exc
        request.state.capability_security=security
        if (not streaming_body and request.method in {"POST","PUT","PATCH"}
                and not hasattr(request,"_body")):
            await bounded_request_body(request,settings.gateway_request_max_bytes,
                settings.gateway_body_idle_timeout_seconds,
                settings.gateway_body_total_timeout_seconds)
        if claims.scope == "job":
            if route.startswith("/v1/models/"):
                if "model" not in claims.operations:
                    raise HTTPException(403, "Model call is outside Job grant scope")
                return claims
            try:
                def required(name: str) -> str:
                    value = request.headers.get(name, "")
                    if not value:
                        raise ValueError("Missing Job grant header: " + name)
                    return value
                def values(name: str) -> set[str]:
                    raw = request.headers.get(name, "[]")
                    parsed = json.loads(raw)
                    if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
                        raise ValueError("Invalid Job grant header: " + name)
                    return set(parsed)
                operation_name = required("x-updream-operation")
                parameter_digest = claims.parameter_digest
                if operation_name == "submit":
                    if streaming_body:
                        raise ValueError("Submit parameter validation cannot use an unbounded streaming body")
                    body = await bounded_request_body(request,settings.gateway_request_max_bytes,
                        settings.gateway_body_idle_timeout_seconds,
                        settings.gateway_body_total_timeout_seconds)
                    if body:
                        try:
                            body_value = json.loads(body)
                        except (ValueError, TypeError):
                            body_value = {"sha256": hashlib.sha256(body).hexdigest(), "size": len(body)}
                    else:
                        body_value = None
                    parameter_digest = hashlib.sha256(json.dumps({
                        "query": sorted(request.query_params.multi_items()), "body": body_value,
                    }, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
                grant_authority.verify_call(
                    token_from(request), route=route,
                    thread_id=required("x-updream-thread-id"),
                    turn_id=required("x-updream-turn-id"),
                    group_id=required("x-updream-group-id"),
                    job_id=required("x-updream-job-id"),
                    generation=int(required("x-updream-job-generation")),
                    sandbox_id=required("x-updream-source-sandbox"),
                    source_identity=required("x-updream-source-sandbox"),
                    descriptor_id=required("x-updream-descriptor-id"),
                    descriptor_version=required("x-updream-descriptor-version"),
                    descriptor_digest=required("x-updream-descriptor-digest"),
                    operation=operation_name,
                    artifact_ids=values("x-updream-artifact-ids"),
                    skill_ids=values("x-updream-skill-ids"),
                    capability_id=request.headers.get("x-updream-capability-id", ""),
                    operation_id=request.headers.get("x-updream-operation-id", ""),
                    network_origin=request.headers.get("x-updream-network-origin", ""),
                    output_scope=request.headers.get("x-updream-output-scope", ""),
                    child_profile_id=request.headers.get("x-updream-child-profile-id", ""),
                    runtime_profile_id=request.headers.get("x-updream-runtime-profile-id", ""),
                    parameter_digest=parameter_digest,
                )
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                raise HTTPException(403, public_exception_code(exc,"capability_scope_invalid")) from exc
        return claims

    @app.get("/v1/media/jobs/{job_id}")
    async def runtime_media_job(job_id: str, request: Request):
        claims = await authorize_runtime_request(request, "/v1/media/jobs")
        value = await activity_store.get_media_job_for_thread(job_id, claims.thread_id)
        if not value:
            raise HTTPException(404, "Media job not found")
        return value

    @app.post("/v1/job-artifacts/emit")
    async def runtime_emit_job_artifact(request: Request, artifact_role: str, item_key: str,
                                        position: int, filename: str,
                                        output_disposition: OutputDisposition,
                                        mime: str = "application/octet-stream"):
        claims = await authorize_runtime_request(request, "/v1/job-artifacts/emit",
            streaming_body=True)
        value = ArtifactEmission(
            job_id=claims.job_id, generation=claims.generation,
            artifact_role=artifact_role, item_key=item_key, position=position,
            filename=filename, output_disposition=output_disposition, declared_mime=mime,
        )
        try:
            return await artifact_gateway.emit(value, request.stream())
        except KeyError as exc:
            raise HTTPException(404, public_exception_code(exc,"resource_not_found")) from exc
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid")) from exc
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict")) from exc

    @app.get("/v1/job-artifacts/{artifact_id}/content")
    async def runtime_fetch_job_artifact(artifact_id:str,request:Request):
        claims=await authorize_runtime_request(request,"/v1/job-artifacts")
        if claims.scope!='turn':raise HTTPException(404,"Job Artifact not found")
        artifact=await activity_store.get_reviewed_job_artifact_for_thread(
            artifact_id,claims.thread_id)
        if not artifact:raise HTTPException(404,"Job Artifact not found")
        try:size=await asyncio.to_thread(objects.size,artifact.object_ref,maximum=artifact.size)
        except Exception as exc:
            raise HTTPException(503,"Job Artifact content is temporarily unavailable") from exc
        if size!=artifact.size:
            raise HTTPException(503,"Job Artifact content is temporarily unavailable")
        filename=Path(artifact.filename).name or "artifact.bin"
        fallback=re.sub(r'[^A-Za-z0-9._-]','_',filename)[:160] or 'artifact.bin'
        headers={"Content-Length":str(artifact.size),
            "X-Updream-Artifact-Sha256":artifact.sha256,
            "Content-Disposition":f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename)}"}
        return StreamingResponse(objects.iter_bytes(artifact.object_ref,maximum=artifact.size),
            media_type=artifact.mime,headers=headers)

    @app.get("/v1/project-files/{project_file_id}/content")
    async def runtime_fetch_project_file(project_file_id:str,request:Request):
        claims=await authorize_runtime_request(request,"/v1/project-files")
        if claims.scope!='turn':raise HTTPException(404,"Project File not found")
        value=await activity_store.frozen_project_file(
            claims.turn_id,claims.thread_id,project_file_id)
        if not value:raise HTTPException(404,"Project File not found")
        try:size=await asyncio.to_thread(objects.size,value.object_ref,maximum=value.size)
        except Exception as exc:
            raise HTTPException(503,"Project File content is temporarily unavailable") from exc
        if size!=value.size:
            raise HTTPException(503,"Project File content is temporarily unavailable")
        try:selected=requested_project_file_range(request.headers.get("range",""),value.size)
        except ValueError as exc:
            raise HTTPException(416,"project_file_range_invalid",
                headers={"Content-Range":f"bytes */{value.size}"}) from exc
        start,end=(selected if selected is not None else (0,value.size-1))
        length=(end-start+1) if value.size else 0
        headers={"Content-Length":str(length),"Accept-Ranges":"bytes",
            "X-Updream-Project-File-Sha256":value.sha256,
            "X-Updream-Project-File-Version":str(value.version)}
        if selected is not None:headers["Content-Range"]=f"bytes {start}-{end}/{value.size}"
        return StreamingResponse(objects.iter_bytes(value.object_ref,maximum=value.size,
            start=start,end=end if value.size else None),media_type=value.mime,headers=headers,
            status_code=206 if selected is not None else 200)

    def prepared_receipt(value):
        receipt=value.model_dump(mode="json")
        receipt["jobs"]=[public_job_view(job) for job in value.jobs]
        return receipt

    @app.post("/v1/job-group-drafts")
    async def runtime_prepare_job_group(value: JobGroupCreate, request: Request):
        claims = await authorize_runtime_request(request, "/v1/job-group-drafts")
        try:value=JobCoordinator.scope_child_group(value,claims)
        except ValueError as exc:
            raise HTTPException(403,public_exception_code(exc,"capability_scope_invalid")) from exc
        if value.thread_id != claims.thread_id or value.origin_turn_id != claims.turn_id:
            raise HTTPException(403, "JobGroup identity is outside Turn capability")
        try:
            owner_id = await activity_store.owner_id_for_thread(claims.thread_id)
            return prepared_receipt(await job_coordinator.prepare_group(owner_id,value))
        except KeyError as exc:
            raise HTTPException(404, public_exception_code(exc,"resource_not_found")) from exc
        except ValueError as exc:
            return job_validation_error(exc)
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict")) from exc

    imports=JobCoordinator(activity_store,import_catalog(),draft_ttl_seconds=settings.media_draft_ttl_seconds)

    @app.get("/v1/references/sources")
    async def reference_sources(request:Request):
        claims=await authorize_runtime_request(request,"/v1/references/sources")
        if claims.scope!="turn":
            raise HTTPException(403,"reference_unavailable")
        owner=await activity_store.owner_id_for_thread(claims.thread_id)
        if not references.visible(owner, restricted=claims.network_access != "public"):
            raise HTTPException(404,"reference_unavailable")
        return JSONResponse({"sources":references.switch.search_sources()},headers={"Cache-Control":"no-store"})

    @app.post("/v1/references/video")
    @app.post("/v1/references/clip")
    async def video_reference(request:Request):
        route=request.scope["path"]
        claims=await authorize_runtime_request(request,route)
        if claims.scope!="turn" or 'bilibili' not in references.switch.search_sources():
            raise HTTPException(403,"reference_source_disabled")
        owner=await activity_store.owner_id_for_thread(claims.thread_id)
        if not references.visible(owner, restricted=claims.network_access != "public"):
            raise HTTPException(404,"reference_unavailable")
        try:
            data=await request.body()
            if route=="/v1/references/video":
                result=await references.video(owner,claims.thread_id,VideoQuery.model_validate_json(data))
                return JSONResponse(result,headers={"Cache-Control":"no-store"})
            selected=ClipSelection.model_validate_json(data)
            # The signed service binds the requested page and CID again at collection.
            spec=import_group(claims.thread_id,claims.turn_id,selected)
            label=(f'B 站静音分析预览 · {selected.video} P{selected.page} · '
                   f'{selected.start_ms}–{selected.end_ms} 毫秒')
            receipt=await imports.prepare_group(owner,spec.model_copy(update={'public_title':label}))
            return prepared_receipt(receipt)
        except ReferenceUnavailable as exc:
            code = exc.args[0] if exc.args else ''
            if code == 'reference_video_rejected':
                raise HTTPException(403, code) from None
            if code in ('reference_video_part_missing', 'reference_video_changed', 'reference_video_invalid'):
                raise HTTPException(422, code) from None
            raise HTTPException(503, 'reference_video_unavailable') from None
        except (ValueError,RuntimeError):
            raise HTTPException(422,'reference_invalid_request') from None

    @app.post("/v1/references/discover")
    @app.post("/v1/references/import")
    async def reference_import(request:Request):
        research=request.scope["path"]=="/v1/references/discover"
        claims=await authorize_runtime_request(request,"/v1/references/discover" if research else "/v1/references/import")
        if claims.scope!="turn":
            raise HTTPException(403,"reference_unavailable")
        owner=await activity_store.owner_id_for_thread(claims.thread_id)
        if not references.visible(owner, restricted=claims.network_access != "public"):
            raise HTTPException(404,"reference_unavailable")
        try:
            if research:
                query=ResearchQuery.model_validate_json(await request.body())
                if query.source not in references.switch.search_sources():
                    raise HTTPException(403,"reference_source_disabled")
                return prepared_receipt(await prepare_research(activity_store,references,imports,
                    owner,claims.thread_id,claims.turn_id,query))
            value=MemberSelection.model_validate_json(await request.body())
            result=await prepare_import(references,imports,owner,claims.thread_id,claims.turn_id,value,manual=False)
            return prepared_receipt(result)
        except ReferenceUnavailable as exc:
            if exc.args == ("reference_cursor_stale",):
                raise HTTPException(409, "reference_cursor_stale") from None
            raise HTTPException(503, "reference_unavailable") from None
        except (ValueError, RuntimeError) as exc:
            if research and exc.args == ("idempotency_conflict",):
                raise HTTPException(409, "reference_request_conflict") from None
            raise HTTPException(422, "reference_invalid_request") from None

    @app.post("/v1/references/resolve")
    @app.post("/v1/references/search")
    async def reference_search(request:Request):
        resolve=request.scope["path"]=="/v1/references/resolve"
        claims=await authorize_runtime_request(request,"/v1/references/resolve" if resolve else "/v1/references/search")
        if claims.scope!="turn":
            raise HTTPException(403,"reference_unavailable")
        owner=await activity_store.owner_id_for_thread(claims.thread_id)
        if not references.visible(owner, restricted=claims.network_access != "public"):
            raise HTTPException(404,"reference_unavailable")
        try:
            value=(ReferenceSelection if resolve else ReferenceQuery).model_validate_json(await request.body())
        except ValueError:
            raise HTTPException(422,"reference_invalid_request") from None
        try:
            read=references.resolve if resolve else references.search
            return await read(owner,claims.thread_id,value)
        except ReferenceUnavailable as exc:
            if exc.args==("reference_cursor_stale",):
                raise HTTPException(409,"reference_cursor_stale") from None
            raise HTTPException(503,"reference_unavailable") from None

    @app.get("/v1/execution/catalog")
    async def runtime_execution_catalog(request:Request):
        claims=await authorize_runtime_request(request,"/v1/execution/catalog")
        owner_id=await activity_store.owner_id_for_thread(claims.thread_id)
        inputs=await activity_store.turn_input_artifacts(claims.turn_id,owner_id)
        metadata=execution_catalog.public_execution_metadata(await readiness.snapshot())
        artifacts=[{
            "artifact_id":item["artifact"].id,"project_file_id":item["project_file_id"],
            "project_path":item["project_path"],"source_type":item["source_type"],
            "sha256":item["artifact"].sha256,"size":item["artifact"].size,
            "mime":item["artifact"].mime} for item in inputs]
        if claims.scope!='job':
            for child in metadata.get("child_execution_profiles", []):
                child["compatible_skill_sets"] = profile_resolver.compatible_skill_sets(
                    child["id"], claims.harness.value)
                child["skill_selection_rule"] = (
                    "For each child, choose skill_ids from a single compatible_skill_sets entry. "
                    "Additional resource and authorization checks still apply.")
            return {"delegation_guidance":(
                "Before each delegation, including after a continuation, use this Turn's input_artifacts. "
                "A prior Job result ID may be fetchable but is not automatically a current input ID. "
                "Match the intended file by project_path and verify sha256 when available. For delegate "
                "inputs use the current artifact_id or exact project_path from that list. For prepare "
                "use the current artifact_id. Do not guess by basename, reuse a stale ID or substitute "
                "a different version. "
                "Children have isolated workspaces and no general Internet access. A URL, a repository "
                "link or a path in your workspace does not give a child the source files. Before "
                "delegating work that depends on external files, use your authorized access to obtain "
                "and verify them. Pass registered artifact IDs in inputs, or include the exact "
                "necessary non-secret source inline when small. If the source cannot be supplied, "
                "keep that dependent step in the Primary. Never send credentials or substitute a "
                "reconstruction for required source. "
                "Before delegation, check each child's complete skill_ids against compatible_skill_sets. "
                "One entry must contain every selected skill. Split incompatible independent work "
                "into distinct children in the same group. For dependent stages, delegate only ready "
                "work, wait for the platform continuation, verify the result and resolve its new "
                "input binding before the next stage. Preserve user constraints in each objective. "
                "Never drop required skills or resubmit a rejected combination unchanged."),
                "child_execution_profiles":metadata.get("child_execution_profiles", []),
                **metadata,"job_group_schema":JobGroupCreate.model_json_schema(),
                "input_artifacts":artifacts,"media_models":media_catalog.public()}
        allowed_operations=set(claims.operation_ids)
        allowed_capabilities=set(claims.capability_ids)
        allowed_skills=set(claims.skill_ids)
        allowed_artifacts=set(claims.artifact_ids)
        return {"job_descriptor":{"id":claims.descriptor_id,"version":claims.descriptor_version,
                "digest":claims.descriptor_digest},
            "operations":[row for row in metadata.get("operations",[])
                if row.get("id") in allowed_operations],
            "capabilities":[row for row in metadata.get("capabilities",[])
                if row.get("id") in allowed_capabilities],
            "skills":[row for row in metadata.get("skills",[]) if row.get("id") in allowed_skills],
            "child_execution_profiles":[],
            "input_artifacts":[row for row in artifacts if row["artifact_id"] in allowed_artifacts],
            "media_models":[]}

    @app.get("/v1/operations/artifact.inspect")
    async def runtime_inspect_artifact(artifact_id:str,request:Request):
        claims=await authorize_runtime_request(request,"/v1/operations/artifact.inspect")
        if claims.scope!='job' or 'artifact.inspect' not in claims.operation_ids:
            raise HTTPException(403,'artifact.inspect is outside Job grant scope')
        if artifact_id not in claims.artifact_ids:
            raise HTTPException(403,'Artifact is outside Job grant scope')
        artifact=await activity_store.get_artifact(artifact_id)
        if not artifact:raise HTTPException(404,'Artifact not found')
        return {'artifact_id':artifact.id,'path':artifact.path,'sha256':artifact.sha256,
            'size':artifact.size,'mime':artifact.mime}

    @app.post("/v1/reviews")
    async def runtime_prepare_review(value:ReviewSubmission,request:Request):
        claims=await authorize_runtime_request(request,"/v1/reviews")
        owner_id=await activity_store.owner_id_for_thread(claims.thread_id)
        if not owner_id:raise HTTPException(404,"Thread not found")
        try:return prepared_receipt(await reviewer.prepare_submission(owner_id,claims.thread_id,claims.turn_id,value))
        except KeyError as exc:raise HTTPException(404,public_exception_code(exc,"resource_not_found")) from exc
        except ValueError as exc:raise HTTPException(422,public_exception_code(exc,"request_invalid")) from exc
        except RuntimeError as exc:raise HTTPException(409,public_exception_code(exc,"request_conflict")) from exc

    async def runtime_draft_owner(draft_id: str, claims):
        value = await activity_store.get_job_group_draft(draft_id)
        if not value or value.thread_id != claims.thread_id:
            raise HTTPException(404, "JobGroupDraft not found")
        return value.owner_id

    @app.get("/v1/job-group-drafts/{draft_id}")
    async def runtime_get_job_group_draft(draft_id: str, request: Request):
        claims = await authorize_runtime_request(request, "/v1/job-group-drafts")
        owner_id = await runtime_draft_owner(draft_id, claims)
        return await activity_store.get_job_group_draft(draft_id, owner_id)

    @app.patch("/v1/job-group-drafts/{draft_id}")
    async def runtime_edit_job_group_draft(draft_id: str, value: JobGroupDraftUpdate, request: Request):
        claims = await authorize_runtime_request(request, "/v1/job-group-drafts")
        owner_id = await runtime_draft_owner(draft_id, claims)
        try:
            return await job_coordinator.edit_group(draft_id, owner_id, value)
        except ValueError as exc:
            return job_validation_error(exc)
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict")) from exc

    @app.get("/v1/job-groups/{group_id}")
    async def runtime_get_job_group(group_id: str, request: Request):
        claims = await authorize_runtime_request(request, "/v1/job-groups")
        group = await activity_store.get_job_group(group_id)
        if not group or group.thread_id != claims.thread_id:
            raise HTTPException(404, "JobGroup not found")
        return {"group": group, "jobs": [public_job_view(job) for job in await activity_store.list_jobs_for_group(group.id)]}

    @app.post("/v1/job-groups/{group_id}/cancel")
    async def runtime_cancel_job_group(group_id: str, request: Request):
        claims = await authorize_runtime_request(request, "/v1/job-groups")
        group = await activity_store.get_job_group(group_id)
        if not group or group.thread_id != claims.thread_id:
            raise HTTPException(404, "JobGroup not found")
        return {"jobs": [public_job_view(job) for job in await job_coordinator.cancel_group(group_id,group.owner_id)]}

    @app.get("/v1/jobs/{job_id}")
    async def runtime_get_job(job_id: str, request: Request):
        claims = await authorize_runtime_request(request, "/v1/jobs")
        value = await activity_store.get_job(job_id)
        if not value or value.thread_id != claims.thread_id:
            raise HTTPException(404, "Job not found")
        return {**public_job_view(value),"cleanup":public_cleanup(await activity_store.get_job_cleanup(job_id),job_id)}

    @app.post("/v1/jobs/{job_id}/cancel")
    async def runtime_cancel_job(job_id: str, request: Request):
        claims = await authorize_runtime_request(request, "/v1/jobs")
        value = await activity_store.get_job(job_id)
        if not value or value.thread_id != claims.thread_id:
            raise HTTPException(404, "Job not found")
        return public_job_view(await job_coordinator.cancel_job(job_id,value.owner_id))

    @app.get("/v1/media/catalog")
    async def runtime_media_catalog(request: Request, kind: str | None = None):
        await authorize_runtime_request(request, "/v1/media/catalog")
        if kind is not None and kind not in {"image", "video", "audio", "model3d"}:
            raise HTTPException(422, "Invalid media kind")
        return {"models": media_catalog.public(kind)}

    @app.post("/v1/media/drafts")
    async def runtime_create_media_draft(request: Request):
        claims = await authorize_runtime_request(request, "/v1/media/drafts")
        try:
            raw = await request.json()
            if not isinstance(raw, dict):
                raise ValueError
            downstream = raw.pop("downstream", [])
            value = MediaDraftCreate.model_validate({**raw, "turn_id": claims.turn_id})
        except ValidationError as exc:
            raise HTTPException(422, validation_detail(exc))
        except (ValueError, TypeError):
            raise HTTPException(422, "Invalid media draft")
        try:
            spec = media_catalog.resolve(value.kind, value.model)
            validate_downstream(media_catalog, value.kind, downstream, value.parameters)
        except ProviderPreflightError as exc:
            raise HTTPException(422, exc.code) from None
        except KeyError:
            raise HTTPException(422, "Media model is not enabled")
        try:
            owner_id = await activity_store.owner_id_for_thread(claims.thread_id)
            if not owner_id:
                raise HTTPException(404, "Thread not found")
            references = await resolve_media_references(activity_store, objects, claims.thread_id,
                owner_id, value.references)
            media_catalog.validate_parameters(value.kind, value.model, value.parameters,
                generation_mode=value.generation_mode, references=references)
        except (ReferenceVideoTooLong, ReferenceVideoDimensions) as exc:
            raise HTTPException(422, exc.detail) from exc
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        try:
            draft, _ = await activity_store.create_media_draft(owner_id, claims.thread_id, value,
                expires_at=now() + timedelta(seconds=settings.media_draft_ttl_seconds), provider_spec=spec,
                reference_snapshots=references)
        except ValueError as exc:
            if str(exc)=="handoff_identity_conflict":
                raise HTTPException(409,"media_draft_idempotency_conflict") from None
            raise HTTPException(422,public_exception_code(exc,"request_invalid")) from None
        except KeyError:
            raise HTTPException(404, "Media Turn not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))
        receipt = {**draft.model_dump(mode="json"), "requires_confirmation": True}
        if downstream:
            receipt["downstream_preflight"] = {"steps": len(downstream), "scope": "declared_constraints_only",
                "unchecked": ["actual_output_metadata", "future_availability", "provider_acceptance"]}
        return receipt

    @app.post("/v1/media/batch/commit")
    async def runtime_commit_media_batch(request: Request):
        claims = await authorize_runtime_request(request, "/v1/media/drafts")
        owner_id = await activity_store.owner_id_for_thread(claims.thread_id)
        if not owner_id:
            raise HTTPException(404, "Thread not found")
        try:
            return await activity_store.seal_media_batch(claims.turn_id, claims.thread_id, owner_id)
        except ValueError as exc:
            if str(exc)=="handoff_identity_conflict":
                raise HTTPException(409,"media_batch_identity_conflict") from None
            raise HTTPException(422,public_exception_code(exc,"request_invalid")) from None
        except KeyError:
            raise HTTPException(404, "Media Turn not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.post("/v1/media/jobs/{job_id}/cancel")
    async def runtime_cancel_media_job(job_id: str, request: Request):
        claims = await authorize_runtime_request(request, "/v1/media/jobs")
        try:
            return await activity_store.request_media_cancel_for_thread(job_id, claims.thread_id)
        except KeyError:
            raise HTTPException(404, "Media job not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.get("/v1/media/jobs/{job_id}/content")
    async def runtime_media_job_content(job_id: str, request: Request):
        claims = await authorize_runtime_request(request, "/v1/media/jobs")
        output = await activity_store.media_job_output_for_thread(job_id, claims.thread_id)
        if not output:
            raise HTTPException(404, "Media output not found")
        reference=output["object_ref"]
        if not re.fullmatch(r"sha256:[a-f0-9]{64}",reference):
            raise HTTPException(409,"artifact_digest_mismatch")
        try:
            size=await asyncio.to_thread(objects.size,reference,maximum=settings.max_artifact_bytes)
        except KeyError:
            raise HTTPException(404,"media_output_not_found")
        except Exception as exc:
            event("media.output.read_failed",level=40,job_id=job_id,exc=exc)
            raise HTTPException(502,"media_output_unavailable")
        if size!=output["size"]:
            raise HTTPException(409,"artifact_size_mismatch")
        return StreamingResponse(objects.iter_bytes(reference,maximum=size),
            media_type=output["mime"] or "application/octet-stream",
            headers={"Content-Length":str(size),"X-Media-Filename":output["filename"],
                "X-Updream-Artifact-Sha256":reference.removeprefix("sha256:")})

    @app.post("/v1/media/jobs/{job_id}/promote")
    async def runtime_promote_media_job(job_id: str, request: Request):
        claims = await authorize_runtime_request(request, "/v1/media/jobs")
        try:
            raw = await request.json()
            return await activity_store.promote_media_job_for_thread(job_id, claims.thread_id,
                str(raw.get("output_role") or ""))
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        except KeyError:
            raise HTTPException(404, "Media Job not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))

    @app.post("/v1/sites/drafts")
    async def runtime_create_site_draft(request: Request, name: str, slug: str,
                                        idempotency_key: str):
        claims = await authorize_runtime_request(request, "/v1/sites/drafts")
        if not 1 <= len(name.strip()) <= 120 or not 8 <= len(idempotency_key) <= 160:
            raise HTTPException(422, "invalid_site_draft")
        try:
            slug = normalize_site_slug(slug)
        except ValueError as exc:
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        declared=request.headers.get("content-length")
        if declared:
            try:declared_size=int(declared)
            except ValueError:raise HTTPException(400,"invalid_content_length")
            if declared_size>MAX_SITE_ARCHIVE_BYTES:raise HTTPException(413,"site_archive_too_large")
        staging_root=settings.data_root/"tmp"/"site-stages"
        ensure_private_directory(staging_root,boundary=settings.data_root/"tmp")
        package=None;archive_path=None
        try:
            with NamedTemporaryFile(dir=staging_root,
                    prefix=f"site-ingress-{os.getpid()}-",delete=False) as stream:
                archive_path=Path(stream.name);digest_builder=hashlib.sha256();archive_size=0
                async for chunk in request.stream():
                    archive_size+=len(chunk)
                    if archive_size>MAX_SITE_ARCHIVE_BYTES:raise HTTPException(413,"site_archive_too_large")
                    digest_builder.update(chunk);stream.write(chunk)
            os.chmod(archive_path,0o600);digest=digest_builder.hexdigest()
            package=await asyncio.to_thread(stage_site_archive,archive_path,staging_root)
            files=package.files
            object_ref,stored_digest=await asyncio.to_thread(objects.put_file,archive_path,
                digest=digest,size=archive_size)
            if stored_digest!=digest:raise ValueError("site_archive_identity_mismatch")
            staged = []
            for value in files:
                file_ref, file_digest = await asyncio.to_thread(objects.put_file,value.source,
                    digest=value.sha256,size=value.size)
                if file_digest != value.sha256:
                    raise ValueError("site_file_identity_mismatch")
                staged.append({"path":value.path, "sha256":value.sha256, "size":value.size,
                    "mime":value.mime, "object_ref":file_ref})
            owner_id = await activity_store.owner_id_for_thread(claims.thread_id)
            if not owner_id:
                raise HTTPException(404, "Thread not found")
            draft, _ = await activity_store.create_site_draft(owner_id, claims.thread_id,
                claims.turn_id, name=name.strip(), slug=slug, idempotency_key=idempotency_key,
                archive_object_ref=object_ref, bundle_sha256=digest, archive_size=archive_size,
                file_count=len(files), total_size=sum(value.size for value in files),
                expires_at=now() + timedelta(seconds=settings.site_draft_ttl_seconds),
                public_base_path=settings.site_public_base_path, files=staged)
        except ValueError as exc:
            if str(exc)=="handoff_identity_conflict":
                raise HTTPException(409,"site_draft_idempotency_conflict") from None
            raise HTTPException(422, public_exception_code(exc,"request_invalid"))
        except KeyError:
            raise HTTPException(404, "Site Turn not found")
        except RuntimeError as exc:
            raise HTTPException(409, public_exception_code(exc,"request_conflict"))
        finally:
            if package:package.remove()
            if archive_path:archive_path.unlink(missing_ok=True)
        return {**draft.model_dump(mode="json"), "requires_confirmation":True}

    @app.get("/v1/sites/jobs/{job_id}")
    async def runtime_site_job(job_id: str, request: Request):
        claims = await authorize_runtime_request(request, "/v1/sites/jobs")
        value = await activity_store.get_site_job_for_thread(job_id, claims.thread_id)
        if not value:
            raise HTTPException(404, "Site deployment job not found")
        return value

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def proxy(path: str, request: Request):
        route = "/" + path
        # Native model history can contain multiple inline image previews. Read
        # it under its own bound after authorization and activity creation.
        claims = await authorize_runtime_request(request, route,
            streaming_body=route.startswith("/v1/models/"))
        prefix = next((candidate for candidate in sorted(upstreams, key=len, reverse=True) if route == candidate or route.startswith(candidate + "/")), None)
        if not prefix:
            raise HTTPException(404, "Gateway route is not configured")
        base_url, credential = upstreams[prefix]
        if prefix.startswith("/v1/models/"):
            harness = Harness(prefix.rsplit("/", 1)[-1])
            try:selected_route = model_routes.preflight(harness,claims.model)
            except ValueError as exc:raise HTTPException(503,str(exc)) from exc
            base_url, credential = selected_route.base_url, selected_route.credential
        if not base_url:
            raise HTTPException(503, "Gateway upstream is not configured")
        client_key = prefix + "\0" + base_url
        client = clients.get(client_key)
        if client is None:
            options = {"limits": MODEL_LIMITS} if prefix.startswith("/v1/models/") else {}
            client = observed_async_client('model-provider',base_url=base_url.rstrip("/"), **options,
                timeout=httpx.Timeout(None, connect=20), trust_env=False)
            clients[client_key] = client
        suffix = upstream_suffix(route, prefix)
        headers = {key: value for key, value in request.headers.items() if key.lower() not in HOP_HEADERS | {"authorization", "x-api-key", "anthropic-api-key"}}
        if credential:
            headers["authorization"] = "Bearer " + credential
            if prefix.endswith(("claude", "deepseek")):
                headers["x-api-key"] = credential
        endpoint_kind=(model_endpoint_kind(harness,suffix)
            if prefix.startswith("/v1/models/") else None)
        if prefix.startswith("/v1/models/") and endpoint_kind is None:
            raise HTTPException(404,"model_route_not_supported")
        observe_model=endpoint_kind in {"generation","compaction"}
        activity = (ModelActivity(activity_store,claims,
            settings.stream_persist_seconds,settings.stream_live_publish_seconds)
            if observe_model else None)
        reservation_id = ""
        ticket = None
        if activity:await activity.start()
        try:
            body = await bounded_request_body(request,
                settings.gateway_model_request_max_bytes if prefix.startswith("/v1/models/")
                    else settings.gateway_request_max_bytes,
                settings.gateway_body_idle_timeout_seconds,
                settings.gateway_body_total_timeout_seconds)
            if prefix.startswith("/v1/models/"):
                try:
                    payload = json.loads(body)
                except (TypeError, ValueError):
                    raise HTTPException(422, "Model request must be JSON")
                if not isinstance(payload, dict):
                    raise HTTPException(422, "Model request must be an object")
                payload["model"] = claims.model
                payload=normalize_model_request(payload,harness=harness,model=claims.model,suffix=suffix)
        except BaseException as exc:
            status=exc.status_code if isinstance(exc,HTTPException) else None
            code=("model_request_too_large" if status==413 and prefix.startswith("/v1/models/")
                else "model_request_invalid" if status in {400,422}
                else "model_request_body_timeout" if status==408 else type(exc).__name__)
            if activity:await activity.finish(status,error_code=code)
            if code=="model_request_too_large":raise HTTPException(413,code) from exc
            raise
        if prefix.startswith("/v1/models/"):
            try:
                security=request.state.capability_security
                breakdown={}
                full_input=estimate_model_input_tokens(payload,len(body),breakdown=breakdown)
                if activity:
                    with suppress(ValueError, TypeError, OverflowError, RecursionError):
                        ticket = await calibration.begin(
                            (claims.nonce, claims.turn_id, harness.value, claims.model,
                             model_routes.health_context(harness, claims.model)),
                            payload, full_input, len(body), generation=endpoint_kind=="generation",
                            claude=harness == Harness.CLAUDE,
                            protocol=(suffix,request.url.query,request.headers.get("anthropic-beta",""),
                                      request.headers.get("anthropic-version","")))
                matched = bool(ticket and ticket.matched)
                candidate = _calibrated_input(harness, ticket, breakdown, full_input)
                apply = (candidate < full_input and f"{harness.value}/{claims.model}" in calibrated_routes)
                estimated_input = candidate if apply else full_input
                requested_output = model_token_reservation(payload,suffix,endpoint_kind,
                    int(security["token_remaining"]),estimated_input,
                    unspent=security.get("token_unspent"),
                    default_output=settings.model_default_output_tokens.get(
                        f"{harness.value}/{claims.model}",8192))
            except HTTPException as exc:
                if activity:await activity.finish(exc.status_code,error_code=str(exc.detail))
                if harness == Harness.CLAUDE and exc.detail == "model_token_budget_exhausted":
                    return _claude_budget_exhausted()
                raise
            if activity:
                reservation_id=activity.request_id
                try:
                    await activity_store.reserve_model_tokens(claims,reservation_id,requested_output)
                except ValueError as exc:
                    code=str(exc)
                    if code=="model_token_budget_exhausted":status=400
                    elif code=="model_token_budget_busy":status=429
                    elif code in {"capability_revoked","capability_expired","capability_identity_conflict",
                            "model_token_reservation_invalid","model_token_reservation_conflict"}:status=409
                    else:status=503;code="capability_authority_unavailable"
                    await activity.finish(status,error_code=code)
                    if harness == Harness.CLAUDE and code == "model_token_budget_exhausted":
                        return _claude_budget_exhausted()
                    raise HTTPException(status,code) from exc
                except Exception as exc:
                    await activity.finish(503,error_code="capability_authority_unavailable")
                    raise HTTPException(503,"capability_authority_unavailable") from exc
                with suppress(Exception):
                    event("model.budget.reserved",turn_id=claims.turn_id,model_request_id=reservation_id,
                        estimated_input_tokens=estimated_input,
                        full_input_estimate=full_input,calibrated_input_estimate=candidate,
                        prefix_matched=matched,calibration_applied=apply,
                        reason=ticket.reason if ticket else "ineligible",
                        reserved_output_tokens=requested_output-estimated_input,
                        reserved_tokens=requested_output,operation=endpoint_kind,**breakdown)
            body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
        upstream = client.build_request(request.method, suffix, params=request.query_params, headers=headers, content=body)
        upstream.headers.update(carrier(getattr(activity,"span",None)))
        timing = ModelTransportTiming() if observe_model else None
        if timing is not None:
            upstream.extensions["trace"] = timing.trace
        started = time.monotonic()
        loop = asyncio.get_running_loop()
        remaining = max(0, claims.expires_at - time.time())
        if endpoint_kind is not None:
            # Preserve time for the terminal receipt without renewing the grant.
            remaining = min(settings.gateway_model_total_timeout_seconds,
                            remaining - min(5.0, remaining * .1))
        deadline = loop.time() + remaining
        try:
            if deadline <= loop.time():
                raise TimeoutError
            async with asyncio.timeout_at(deadline):
                if reservation_id:
                    response = await _send_model(client, upstream, settings, deadline, timing,
                        revocable_tasks, activity_store, claims, reservation_id)
                else:
                    response = await send_with_start_timeout(client, upstream, settings.gateway_model_start_timeout_seconds)
        except TimeoutError as exc:
            if activity:
                await activity.finish(error_code="model_request_total_timeout")
            if reservation_id:
                await activity_store.finalize_model_tokens(reservation_id,None)
            raise HTTPException(504,"model_request_total_timeout") from exc
        except BaseException as exc:
            if activity:
                code = ("model_start_timeout" if isinstance(exc, HTTPException)
                        and exc.status_code == 504 else type(exc).__name__)
                await activity.finish(error_code=code)
            if reservation_id:
                # A failed connection or pool acquisition never sent the request.
                unsent = timing.sending is None and (
                    isinstance(exc, (httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ConnectError))
                    or (isinstance(exc, HTTPException) and exc.status_code == 504
                        and timing.connect_started is not None and timing.connected is None))
                await activity_store.finalize_model_tokens(reservation_id, 0 if unsent else None)
            raise
        upstream_id=request_reference(response.headers.get("x-request-id")) or request_reference(
            response.headers.get("request-id"))
        if activity:
            activity.header_ms = round((time.monotonic() - started) * 1000)
            activity.upstream_request_id=upstream_id
        event("upstream.response.headers",level=logging.WARNING if response.status_code>=400 else logging.INFO,
            turn_id=claims.turn_id,model=claims.model,header_ms=round((time.monotonic()-started)*1000,3),
            **(timing.fields() if timing else {}),
            **{"http.response.status_code":response.status_code},request_bytes=len(body),
            model_request_id=activity.request_id if activity else None,upstream_request_id=upstream_id or None)
        try:
            async with asyncio.timeout_at(deadline):
                await activity_store.authorize_capability(claims,"check")
        except TimeoutError as exc:
            await response.aclose()
            expired = loop.time() >= deadline
            code = "model_request_total_timeout" if expired else "capability_authority_unavailable"
            if activity:await activity.finish(error_code=code)
            if reservation_id:await activity_store.finalize_model_tokens(reservation_id,None)
            raise HTTPException(504 if expired else 503, code) from exc
        except ValueError:
            await response.aclose()
            if activity:
                await activity.finish(error_code="capability_revoked")
            if reservation_id:
                await activity_store.finalize_model_tokens(reservation_id,None)
            raise HTTPException(401, "Capability token expired or revoked")
        except Exception as exc:
            await response.aclose()
            if activity:await activity.finish(error_code="capability_authority_unavailable")
            if reservation_id:await activity_store.finalize_model_tokens(reservation_id,None)
            raise HTTPException(503,"capability_authority_unavailable") from exc
        iterator=response.aiter_bytes().__aiter__();first_chunk=None
        try:
            async with asyncio.timeout_at(deadline):
                first_chunk=await asyncio.wait_for(iterator.__anext__(),
                    timeout=settings.gateway_model_idle_timeout_seconds)
        except StopAsyncIteration:
            if activity and "text/event-stream" in response.headers.get("content-type",""):
                await response.aclose();await activity.finish(error_code="stream_incomplete")
                if reservation_id:await activity_store.finalize_model_tokens(reservation_id,None)
                raise HTTPException(502,"model_stream_incomplete")
        except TimeoutError as exc:
            await response.aclose()
            code = "model_request_total_timeout" if loop.time() >= deadline else "model_response_idle_timeout"
            if activity:await activity.finish(error_code=code)
            if reservation_id:await activity_store.finalize_model_tokens(reservation_id,None)
            raise HTTPException(504,code) from exc
        active[claims.nonce].add(response)

        token_finalized=False
        provisional=False
        async def finalize_tokens(*, complete=False):
            nonlocal token_finalized, provisional
            if not reservation_id or (token_finalized and not provisional):return
            receipt=None
            if activity and response.is_success:
                if activity.probe.output_limit_reached:
                    receipt=activity.probe.output_limit_usage
                elif activity.probe.failed:
                    receipt=activity.probe.failure_usage
                elif complete and activity.probe.input_tokens is not None and activity.probe.output_tokens is not None:
                    receipt=activity.probe.token_usage
            usage=(receipt.budget_charge(settings.model_cache_read_budget_percent,
                    settings.model_cache_write_budget_percent) if receipt is not None else None)
            if token_finalized and usage is None:return
            await activity_store.finalize_model_tokens(reservation_id,usage)
            token_finalized=True
            provisional=usage is None
            if ticket is not None and not provisional:
                calibration.finish(ticket, activity.probe.input_tokens if (
                    response.is_success and not activity.probe.failed
                ) else None)

        async def observe_chunk(chunk):
            if activity:
                await activity.observe(chunk)
                if activity.probe.completed or activity.probe.failed:
                    request=getattr(response,"_request",None)
                    observation=(request.extensions.get("updream.observation") if request else None)
                    if observation is not None and activity.probe.completed:
                        observation["terminal_success"]=True
                    await activity.finish(response.status_code)
                    await finalize_tokens(complete=activity.probe.completed)

        first_arrival=loop.time()
        async def content():
            stream_error = ""
            arrival=first_arrival
            request_id=activity.request_id if activity else ""
            try:
                chunk = first_chunk
                while True:
                    if chunk is not None:
                        if loop.time() >= deadline:
                            raise TimeoutError
                        processing=loop.time()
                        async with asyncio.timeout_at(deadline):
                            await observe_chunk(chunk)
                        if activity:
                            record_stage("gateway_observe",loop.time()-processing,request_id=request_id)
                        # Never leave a timeout active in the consumer's task across yield.
                        sending=loop.time()
                        yield chunk
                        if activity:
                            record_stage("gateway_send",loop.time()-sending,request_id=request_id)
                    if loop.time() >= deadline:
                        raise TimeoutError
                    async with asyncio.timeout_at(deadline):
                        try:
                            waiting=loop.time()
                            chunk=await asyncio.wait_for(iterator.__anext__(),
                                timeout=settings.gateway_model_idle_timeout_seconds)
                            received=loop.time()
                            if activity:
                                record_stage("upstream_wait",received-waiting,request_id=request_id)
                                record_stage("upstream_gap",received-arrival,request_id=request_id)
                            arrival=received
                        except StopAsyncIteration:
                            break
                        except TimeoutError as exc:
                            if activity and activity.probe.completed:return
                            raise ModelUpstreamIdleTimeout("model_response_idle_timeout") from exc
            except TimeoutError as exc:
                if isinstance(exc, ModelUpstreamIdleTimeout):
                    stream_error = type(exc).__name__
                    raise
                if activity and activity.probe.completed:
                    return
                stream_error = "model_request_total_timeout"
                raise TimeoutError(stream_error) from exc
            except BaseException as exc:
                stream_error = "" if activity and activity.probe.completed and isinstance(exc, asyncio.CancelledError) else type(exc).__name__
                raise
            finally:
                if activity and response.status_code == 200 and "text/event-stream" in response.headers.get("content-type", "") and not activity.probe.completed:
                    stream_error = stream_error or "stream_incomplete"
                async def finalize():
                    try:
                        await response.aclose()
                    finally:
                        active[claims.nonce].discard(response)
                        if not active[claims.nonce]:
                            active.pop(claims.nonce, None)
                        if activity:
                            await activity.finish(response.status_code, stream_error)
                            await finalize_tokens(complete=not stream_error and not activity.probe.failed)
                # ASGI disconnect cancellation must not cancel the durable receipt.
                finalizer = asyncio.create_task(finalize())
                timing_finalizers.add(finalizer)
                finalizer.add_done_callback(timing_finalizers.discard)
                await asyncio.shield(finalizer)

        response_headers = {key: value for key, value in response.headers.items() if key.lower() not in HOP_HEADERS | {"content-encoding"}}
        return StreamingResponse(content(), status_code=response.status_code, headers=response_headers, media_type=response.headers.get("content-type"))

    return app


def run() -> None:
    settings = load_settings()
    configure("gateway", settings.data_root / "logs", settings)
    app=create_gateway(settings)
    config=uvicorn.Config(app,host=settings.gateway_bind_host,port=settings.gateway_bind_port,
        log_config=None,access_log=False)
    if settings.service_instance_count==1:
        uvicorn.Server(config).run()
        return
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEPORT,1)
        listener.bind((settings.gateway_bind_host,settings.gateway_bind_port))
        uvicorn.Server(config).run(sockets=[listener])


if __name__ == "__main__":
    run()
