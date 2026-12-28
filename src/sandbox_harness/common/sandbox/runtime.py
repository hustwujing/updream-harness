from __future__ import annotations

from sandbox_harness.common.observability.observability import (observed, event, enrich, carrier, add_link, telemetry)
from sandbox_harness.common.observability.http import (observed_async_client)

import asyncio
import gzip
import hashlib
import json
import logging
import os
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, aclosing, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote,urljoin

import httpx

from sandbox_harness.common.process.identity import (_process_start)
from sandbox_harness.common.contracts.domain import (Attachment, RuntimeEvent, RuntimeResult)
from sandbox_harness.common.contracts.persistent_workspace import (PersistentWorkspaceMount)
from sandbox_harness.common.contracts.projectfs import (ProjectFSConfiguration,
    ProjectFSError,ProjectFSErrorCode,ProjectFSFailure,projectfs_error)
from sandbox_harness.common.sandbox.sandbox import (Sandbox)
from sandbox_harness.common.contracts.sandbox_contracts import (SandboxBackend)
from sandbox_harness.common.storage.directories import (ensure_private_directory)
from sandbox_harness.common.storage.objects import (ReplayableObjectChunks)


logger = logging.getLogger(__name__)
PROJECT_UPLOAD_CHUNK_BYTES = 4 * 1024 * 1024


class RuntimeStreamInterrupted(RuntimeError):
    """The existing execution could not be reattached; never replay its input."""


class RuntimeTransferError(ValueError):
    """A Runtime object could not cross the bounded durability boundary."""

    def __init__(self, error_code: str):
        self.error_code = error_code
        super().__init__(error_code)


@dataclass(frozen=True)
class StagedRuntimeObject:
    path: Path
    size: int
    sha256: str
    content_type: str = "application/octet-stream"
    snapshot_id: str = ""
    reused_bytes: int = 0

    def remove(self) -> None:
        self.path.unlink(missing_ok=True)




def _reap_stale_downloads(root: Path) -> None:
    ensure_private_directory(root,boundary=root.parent)
    for path in root.glob(".runtime-download-*-*-*"):
        parts = path.name.split("-", 4)
        try:
            pid = int(parts[2]); started = parts[3]
        except (ValueError, IndexError):
            continue
        if _process_start(pid) != started:
            path.unlink(missing_ok=True)


# Includes JSON envelope overhead above the 16 MiB native Harness line.
RUNTIME_FRAME_BYTES = 32 * 1024 * 1024


class RuntimeFrameTooLarge(RuntimeStreamInterrupted):
    error_code = "runtime_frame_too_large"


async def _ndjson_lines(chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    # HTTPX aiter_lines also splits on Unicode separators legal inside JSON strings.
    pending = bytearray()
    async for chunk in chunks:
        start = 0
        while (end := chunk.find(b"\n", start)) >= 0:
            if len(pending) + end - start > RUNTIME_FRAME_BYTES:
                raise RuntimeFrameTooLarge("runtime_frame_too_large")
            pending.extend(chunk[start:end])
            yield bytes(pending).removesuffix(b"\r")
            pending.clear()
            start = end + 1
        if len(pending) + len(chunk) - start > RUNTIME_FRAME_BYTES:
            raise RuntimeFrameTooLarge("runtime_frame_too_large")
        pending.extend(chunk[start:])
    if pending:
        yield bytes(pending)


class RuntimeClient:
    def __init__(self, *, timeout_seconds: int = 3600, reattach_attempts: int = 8,
                 reattach_max_delay_seconds: float = 4,
                 request_retry_attempts: int = 4,
                 request_retry_initial_delay_seconds: float = 1,
                 request_retry_backoff_multiplier: float = 2,
                 request_retry_max_delay_seconds: float = 10,
                 checkpoint_upload_concurrency:int=4,
                 checkpoint_download_concurrency:int=4,
                 checkpoint_download_timeout_seconds:int=900,
                 bundle_dir: Path | None = None, default_bundle_digest: str = "",
                 code_bundle_dir: Path | None = None, default_code_bundle_digest: str = "",
                 transport: httpx.AsyncBaseTransport | None = None,
                 staging_root: Path | None = None,backend:SandboxBackend|None=None):
        self.timeout = httpx.Timeout(timeout_seconds, connect=20)
        self.reattach_attempts = reattach_attempts
        self.reattach_max_delay_seconds = reattach_max_delay_seconds
        self.request_retry_attempts=max(1,int(request_retry_attempts))
        self.request_retry_initial_delay_seconds=max(0.1,float(
            request_retry_initial_delay_seconds))
        self.request_retry_backoff_multiplier=max(1,float(request_retry_backoff_multiplier))
        self.request_retry_max_delay_seconds=max(0.1,float(request_retry_max_delay_seconds))
        self.checkpoint_upload_concurrency=max(1,min(16,int(
            checkpoint_upload_concurrency)))
        self.checkpoint_download_concurrency=max(1,min(16,int(
            checkpoint_download_concurrency)))
        self.checkpoint_download_timeout_seconds=max(60,min(7200,int(
            checkpoint_download_timeout_seconds)))
        self._compression_lock = asyncio.Lock()
        self._compressed_bundle: tuple[str, bytes] | None = None
        self.bundle_dir = bundle_dir
        self.default_bundle_digest = default_bundle_digest
        self.code_bundle_dir = code_bundle_dir
        self.default_code_bundle_digest = default_code_bundle_digest
        self.transport = transport
        self.backend=backend
        self._endpoint_refresh:set[str]=set()
        self.staging_root = (staging_root or Path.cwd() / ".data" / "tmp" / "runtime-downloads").resolve()
        self.process_start = _process_start(os.getpid()) or "unknown"

    async def _resolve_endpoint(self,sandbox:Sandbox,*,force_refresh:bool=False)->None:
        if self.backend is None:return
        force_refresh=force_refresh or sandbox.id in self._endpoint_refresh
        endpoint=await self.backend.endpoint(sandbox,8080,force_refresh=force_refresh)
        self._endpoint_refresh.discard(sandbox.id)
        sandbox.runtime_url=endpoint.url;sandbox.runtime_headers=dict(endpoint.headers)

    def _raise_for_status(self,sandbox:Sandbox,response:httpx.Response)->None:
        if self.backend is not None and response.status_code in {401,403}:
            self._endpoint_refresh.add(sandbox.id)
        response.raise_for_status()

    def _request_retry_delay(self,attempt:int)->float:
        return min(self.request_retry_max_delay_seconds,
            self.request_retry_initial_delay_seconds*(
                self.request_retry_backoff_multiplier**attempt))

    async def _request_with_startup_retry(self,client:httpx.AsyncClient,method:str,
                                          path:str,*,retry_conflicts:frozenset[str]=frozenset(),
                                          **kwargs)->httpx.Response:
        """Retry idempotent Runtime reads/uploads, never execution submission."""
        retryable={429,502,503,504}
        for attempt in range(self.request_retry_attempts):
            try:
                response=await client.request(method,path,**kwargs)
                conflict=""
                if response.status_code==409 and retry_conflicts:
                    try:conflict=str(response.json().get("detail") or "")
                    except (TypeError,ValueError):pass
                if (response.status_code not in retryable and conflict not in retry_conflicts
                        or attempt==self.request_retry_attempts-1):return response
            except (httpx.TimeoutException,httpx.TransportError):
                if attempt==self.request_retry_attempts-1:raise
            await asyncio.sleep(self._request_retry_delay(attempt))
        raise RuntimeError("unreachable")

    async def _download(self, sandbox: Sandbox, path: str, *, maximum: int,
                        error_code: str, params: dict | None = None) -> StagedRuntimeObject:
        await self._resolve_endpoint(sandbox)
        if maximum < 0:
            raise RuntimeTransferError(error_code)
        _reap_stale_downloads(self.staging_root)
        for attempt in range(self.request_retry_attempts):
            temporary:Path|None=None
            try:
                async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                        headers={**sandbox.runtime_headers, **carrier()}, timeout=300,
                        trust_env=False, transport=self.transport) as client:
                    async with client.stream("GET", path, params=params) as response:
                        self._raise_for_status(sandbox,response)
                        raw_length=response.headers.get("content-length");declared=None
                        if raw_length is not None:
                            try:declared=int(raw_length)
                            except ValueError as exc:
                                raise RuntimeTransferError("runtime_content_length_invalid") from exc
                            if declared<0:raise RuntimeTransferError("runtime_content_length_invalid")
                            if declared>maximum:raise RuntimeTransferError(error_code)
                        with NamedTemporaryFile(dir=self.staging_root,
                                prefix=f".runtime-download-{os.getpid()}-{self.process_start}-",
                                delete=False) as stream:
                            temporary=Path(stream.name);size=0;digest=hashlib.sha256()
                            async for chunk in response.aiter_raw():
                                if size+len(chunk)>maximum:raise RuntimeTransferError(error_code)
                                stream.write(chunk);digest.update(chunk);size+=len(chunk)
                            if declared is not None and size!=declared:
                                raise RuntimeTransferError("runtime_transfer_size_mismatch")
                            stream.flush();os.fsync(stream.fileno())
                        return StagedRuntimeObject(path=temporary,size=size,
                            sha256=digest.hexdigest(),content_type=response.headers.get(
                                "content-type","application/octet-stream"))
            except (httpx.TimeoutException,httpx.TransportError):
                if temporary is not None:temporary.unlink(missing_ok=True)
                if attempt==self.request_retry_attempts-1:raise
                await asyncio.sleep(self._request_retry_delay(attempt))
            except BaseException:
                if temporary is not None:temporary.unlink(missing_ok=True)
                raise
        raise RuntimeError("unreachable")

    @staticmethod
    def _verified_content(path: Path, digest: str) -> bytes:
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError("runtime_bundle_digest_mismatch")
        return data

    async def _compress_verified_content(self, digest: str, data: bytes) -> bytes:
        # One bounded entry per client. Do not retain source bytes or signatures.
        async with self._compression_lock:
            cached = self._compressed_bundle
            if cached is not None and cached[0] == digest:
                return cached[1]
            compressed = await asyncio.to_thread(gzip.compress, data, 6, mtime=0)
            if len(compressed) <= 16 * 1024 * 1024:
                self._compressed_bundle = (digest, compressed)
            return compressed

    async def _install_bundles(self, sandbox: Sandbox, client: httpx.AsyncClient, *,
                               code_digest: str, bundle_digest: str) -> None:
        if code_digest:
            if not self.code_bundle_dir:
                raise RuntimeError("runtime_code_bundle_directory_missing")
            code_path = self.code_bundle_dir / (code_digest + ".tar")
            code = await asyncio.to_thread(code_path.read_bytes)
            signature = await asyncio.to_thread(
                (self.code_bundle_dir / (code_digest + ".sig")).read_bytes)
            if hashlib.sha256(code).hexdigest() != code_digest:
                raise RuntimeError("runtime_code_bundle_digest_mismatch")
            status = await self._request_with_startup_retry(client,"GET","/bootstrap/code-bundle")
            self._raise_for_status(sandbox,status)
            if status.json().get("sha256") != code_digest:
                response = await self._request_with_startup_retry(client,"PUT","/bootstrap/code-bundle", params={"sha256": code_digest},
                    content=code, headers={"Content-Type": "application/x-tar",
                        "X-Runtime-Bundle-Signature": signature.hex()},
                    retry_conflicts=frozenset({"runtime_child_start_timeout"}))
                self._raise_for_status(sandbox,response)
        if bundle_digest:
            if not self.bundle_dir:
                raise RuntimeError("runtime_bundle_directory_missing")
            bundle_path = self.bundle_dir / (bundle_digest + ".tar")
            bundle = await asyncio.to_thread(self._verified_content, bundle_path, bundle_digest)
            signature = await asyncio.to_thread(
                (self.bundle_dir / (bundle_digest + ".sig")).read_bytes)
            status = await self._request_with_startup_retry(client,"GET","/v1/runtime-bundle")
            self._raise_for_status(sandbox,status)
            if status.json().get("sha256") != bundle_digest:
                compressed = await self._compress_verified_content(bundle_digest, bundle)
                response = await self._request_with_startup_retry(client,"PUT","/v1/runtime-bundle", params={"sha256": bundle_digest},
                    content=compressed, headers={"Content-Type": "application/x-tar",
                        "Content-Encoding": "gzip",
                        "X-Uncompressed-Content-Length": str(len(bundle)),
                        "X-Runtime-Bundle-Signature": signature.hex()})
                self._raise_for_status(sandbox,response)

    @observed("runtime.prepare")
    async def prepare(self, sandbox: Sandbox) -> None:
        """Activate signed Runtime code/content without granting execution access."""
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers, **carrier()}, timeout=20,
                trust_env=False, transport=self.transport) as client:
            await self._install_bundles(sandbox, client,
                code_digest=self.default_code_bundle_digest,
                bundle_digest=self.default_bundle_digest)

    @observed("runtime.configure")
    async def inject(self, sandbox: Sandbox, *, capability_token: str, gateway_url: str, proxy_url: str, harness: str, model: str,
                     model_start_timeout_seconds: float = 150, event_idle_timeout_seconds: float = 900,
                     defer_skill_install: bool = False, runtime_bundle_digest: str = "",
                     runtime_code_bundle_digest: str = "", runtime_profile_id: str = "",
                     skill_ids: list[str] | None = None, skill_digests: dict[str, str] | None = None,
                     child_mode: bool = False, reviewer_mode: bool = False, delegation_depth: int = 0,
                     task_mode: bool = False,
                     telemetry_metrics_enabled: bool = False,
                     stderr_log_max_bytes: int = 1024,
                     logical_thread_id: str = "", logical_turn_id: str = "",
                     logical_job_id: str = "", child_output_checks: list[dict] | None = None,
                     persistent_workspace:PersistentWorkspaceMount|None=None,
                     persistent_workspace_superseded_generations:int=2) -> None:
        await self._resolve_endpoint(sandbox)
        bundle_digest = runtime_bundle_digest or self.default_bundle_digest
        code_digest = runtime_code_bundle_digest or self.default_code_bundle_digest
        payload = {"capability_token": capability_token, "gateway_url": gateway_url,
            "harness": harness, "model": model, "proxy_url": proxy_url,
            "model_start_timeout_seconds": model_start_timeout_seconds,
            "event_idle_timeout_seconds": event_idle_timeout_seconds,
            "defer_skill_install": defer_skill_install,
            "runtime_bundle_digest": bundle_digest,
            "runtime_profile_id":runtime_profile_id,"skill_ids":skill_ids or [],
            "skill_digests":skill_digests or {},"child_mode":child_mode,
            "task_mode":task_mode,
            "delegation_depth":delegation_depth,
            "telemetry_metrics_enabled":telemetry_metrics_enabled,
            "stderr_log_max_bytes":stderr_log_max_bytes,
            "thread_id":logical_thread_id or sandbox.thread_id,
            "turn_id":logical_turn_id or sandbox.turn_id,"sandbox_id":sandbox.id,
            "job_id":logical_job_id}
        if child_mode and reviewer_mode:
            payload["reviewer_mode"] = True
        if child_mode and child_output_checks:
            payload["child_output_checks"]=child_output_checks
        if persistent_workspace:
            payload.update({
                'persistent_workspace_mount_dir':persistent_workspace.mount_dir,
                'persistent_workspace_binding_id':persistent_workspace.binding_id,
                'persistent_workspace_generation':persistent_workspace.generation,
                'persistent_workspace_superseded_generations':(
                    persistent_workspace_superseded_generations)})
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url, headers={**sandbox.runtime_headers,**carrier()}, timeout=20,
            trust_env=False, transport=self.transport) as client:
            await self._install_bundles(sandbox, client,
                code_digest=code_digest, bundle_digest=bundle_digest)
            response = await self._request_with_startup_retry(
                client,"POST","/v1/configure",json=payload)
            self._raise_for_status(sandbox,response)

    async def configure_user_skills(self,sandbox:Sandbox,skills:list[dict],progress=None,
                                    content_loader=None)->dict:
        public=[]
        for skill in skills:
            public.append({key:skill[key] for key in (
                "skill_id","version_id","slug","digest","mode","name","description")} | {
                "files":[{key:item[key] for key in ("path","sha256","size","mime")}
                    for item in skill["files"]]})
        encoded=json.dumps(public,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode()
        config_id=hashlib.sha256(encoded).hexdigest();await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=300,
                trust_env=False,transport=self.transport) as client:
            current=await self._request_with_startup_retry(client,"GET","/v1/user-skills")
            self._raise_for_status(sandbox,current)
            if current.json().get("config_id")==config_id:
                if progress:await progress(sum(len(skill["files"]) for skill in skills),
                    sum(item["size"] for skill in skills for item in skill["files"]))
                return {"configured":True,"replayed":True,"config_id":config_id,
                    "skill_count":len(skills)}
            semaphore=asyncio.Semaphore(4)
            progress_lock=asyncio.Lock();completed=completed_bytes=0
            async def upload(skill,item):
                nonlocal completed,completed_bytes
                async with semaphore:
                    content=item.get("content")
                    if content is None and content_loader:content=await content_loader(item)
                    if not isinstance(content,(bytes,bytearray)):
                        raise RuntimeTransferError("user_skill_content_missing")
                    response=await self._request_with_startup_retry(client,"PUT",
                        f"/v1/user-skills/staging/{config_id}/{skill['skill_id']}/"+
                        quote(item["path"],safe="/"),
                        params={"size":item["size"],"sha256":item["sha256"]},content=content,
                        headers={"Content-Type":item["mime"],"Content-Length":str(item["size"])})
                    self._raise_for_status(sandbox,response)
                    async with progress_lock:
                        completed+=1;completed_bytes+=item["size"]
                        if progress:await progress(completed,completed_bytes)
            await asyncio.gather(*(upload(skill,item) for skill in skills for item in skill["files"]))
            response=await self._request_with_startup_retry(client,"POST","/v1/user-skills/configure",
                json={"config_id":config_id,"skills":public})
            self._raise_for_status(sandbox,response);return response.json()

    async def restore_persistent_checkpoint(self,sandbox:Sandbox,reference:str,size:int)->bool:
        digest=reference.removeprefix('sha256:')
        if not re.fullmatch(r'[0-9a-f]{64}',digest):return False
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=120,trust_env=False,
                transport=self.transport) as client:
            response=await client.post('/v1/persistent-workspace/restore',json={
                'sha256':digest,'size':size})
            if response.status_code in {404,409}:return False
            self._raise_for_status(sandbox,response)
            return bool(response.json().get('restored'))

    async def publish_persistent_checkpoint(self,sandbox:Sandbox,reference:str,size:int,*,snapshot_id:str="")->bool:
        digest=reference.removeprefix('sha256:')
        if not re.fullmatch(r'[0-9a-f]{64}',digest):return False
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=300,trust_env=False,
                transport=self.transport) as client:
            response=await client.post('/v1/persistent-workspace/checkpoints',json={
                'sha256':digest,'size':size,**({'snapshot_id':snapshot_id} if snapshot_id else {})})
            if response.status_code==409:
                try:detail=str(response.json().get('detail') or '')
                except ValueError:detail=''
                if detail=='persistent_workspace_quota_exceeded':
                    raise RuntimeTransferError(detail)
                return False
            if response.status_code==404:return False
            self._raise_for_status(sandbox,response)
            return response.json().get('sha256')==digest

    @observed("workspace.restore")
    async def restore(self, sandbox: Sandbox, archive, *, size: int) -> None:
        if size>8*1024*1024:
            await self._restore_checkpoint_chunks(sandbox,archive,size=size)
            return
        async with self._checkpoint_requests(sandbox,timeout=120) as request:
            response=await request("PUT","/v1/checkpoint",content=archive,
                headers={"Content-Type":"application/x-tar","Content-Length":str(size)})
            self._raise_for_status(sandbox,response)

    @asynccontextmanager
    async def _checkpoint_requests(self,sandbox:Sandbox,*,timeout:int):
        """Refresh only the route to this sandbox. Keep the upload identity and bytes."""
        async with AsyncExitStack() as clients:
            async def connect(refresh):
                await self._resolve_endpoint(sandbox,force_refresh=refresh)
                return await clients.enter_async_context(observed_async_client(
                    'sandbox-runtime',base_url=sandbox.runtime_url,
                    headers={**sandbox.runtime_headers,**carrier()},timeout=timeout,
                    trust_env=False,transport=self.transport))

            current=await connect(False)
            lock=asyncio.Lock()
            refreshes=0
            async def request(method,path,**kwargs):
                nonlocal current,refreshes
                attempts=1 if method=="DELETE" else self.request_retry_attempts
                for attempt in range(attempts):
                    client=current
                    try:
                        response=await client.request(method,path,**kwargs)
                        if response.status_code not in {408,429,502,503,504} or attempt+1==attempts:
                            return response
                        refresh=response.status_code!=429
                    except httpx.TransportError:
                        if attempt+1==attempts:
                            if self.backend is not None:self._endpoint_refresh.add(sandbox.id)
                            raise
                        refresh=True
                    await asyncio.sleep(self._request_retry_delay(attempt))
                    if refresh and self.backend is not None:
                        # Concurrent failed chunks share one route refresh. In-flight
                        # requests keep the old client's matching credentials until done.
                        async with lock:
                            if client is current and refreshes<self.request_retry_attempts-1:
                                current=await connect(True)
                                refreshes+=1
                raise RuntimeError('unreachable')
            yield request

    async def _restore_checkpoint_chunks(self,sandbox:Sandbox,content,*,size:int)->None:
        upload_id=uuid.uuid4().hex;upload_path='/v1/checkpoint/uploads/'+upload_id
        issued_at=int(time.time());digest=hashlib.sha256();offset=0;pending=bytearray()
        tasks:set[asyncio.Task]=set()
        async with self._checkpoint_requests(sandbox,timeout=300) as request:
            async def send_chunk(chunk_offset,body):
                response=await request('PUT',
                    upload_path+'/chunks/'+str(chunk_offset),content=body,
                    headers={'Content-Type':'application/octet-stream'})
                self._raise_for_status(sandbox,response)
                if response.json()!={'bytes':len(body),'offset':chunk_offset}:
                    raise RuntimeTransferError('checkpoint_upload_chunk_receipt_mismatch')
            async def schedule(body):
                nonlocal offset,tasks
                chunk_offset=offset;offset+=len(body);digest.update(body)
                tasks.add(asyncio.create_task(send_chunk(chunk_offset,body),
                    name='checkpoint-chunk-'+str(chunk_offset)))
                if len(tasks)>=self.checkpoint_upload_concurrency:
                    done,tasks=await asyncio.wait(tasks,
                        return_when=asyncio.FIRST_COMPLETED)
                    results=await asyncio.gather(*done,return_exceptions=True)
                    failure=next((value for value in results
                        if isinstance(value,BaseException)),None)
                    if failure is not None:raise failure
            try:
                response=await request('GET','/v1/checkpoint/uploads')
                self._raise_for_status(sandbox,response);protocol=response.json()
                epoch=protocol.get('epoch');chunk_size=protocol.get('chunk_bytes')
                if not isinstance(epoch,str) or len(epoch)!=32:
                    raise RuntimeTransferError('checkpoint_upload_epoch_invalid')
                if not isinstance(chunk_size,int) or not 0<chunk_size<=1024*1024:
                    raise RuntimeTransferError('checkpoint_upload_chunk_limit_invalid')
                response=await request('PUT',upload_path,
                    params={'size':size,'issued_at':issued_at,'epoch':epoch})
                self._raise_for_status(sandbox,response)
                if response.json().get('chunk_bytes')!=chunk_size:
                    raise RuntimeTransferError('checkpoint_upload_chunk_limit_changed')
                try:
                    async for part in content:
                        if offset+len(pending)+len(part)>size:
                            raise RuntimeTransferError('runtime_transfer_size_mismatch')
                        view=memoryview(part)
                        while view:
                            length=min(chunk_size-len(pending),len(view))
                            pending.extend(view[:length]);view=view[length:]
                            if len(pending)==chunk_size:
                                await schedule(bytes(pending));pending.clear()
                    if pending:await schedule(bytes(pending))
                    if tasks:await asyncio.gather(*tasks)
                except BaseException:
                    for task in tasks:task.cancel()
                    await asyncio.gather(*tasks,return_exceptions=True)
                    raise
                if offset!=size:raise RuntimeTransferError('runtime_transfer_size_mismatch')
                response=await request('POST',
                    upload_path+'/commit',params={'sha256':digest.hexdigest()})
                self._raise_for_status(sandbox,response);receipt=response.json()
                if (not receipt.get('restored') or receipt.get('bytes')!=size
                        or receipt.get('sha256')!=digest.hexdigest()):
                    raise RuntimeTransferError('checkpoint_upload_receipt_mismatch')
            finally:
                try:await request('DELETE',upload_path,timeout=5)
                except httpx.HTTPError:pass

    async def put_attachment(self,sandbox:Sandbox,name:str,data:bytes,mime:str,progress=None)->None:
        if len(data)>PROJECT_UPLOAD_CHUNK_BYTES:
            async def chunks():
                for offset in range(0,len(data),PROJECT_UPLOAD_CHUNK_BYTES):
                    yield data[offset:offset+PROJECT_UPLOAD_CHUNK_BYTES]
            await self._put_attachment_chunks(sandbox,name,chunks(),size=len(data),mime=mime,
                progress=progress)
            return
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url, headers={**sandbox.runtime_headers,**carrier()}, timeout=300, trust_env=False,transport=self.transport) as client:
            response = await self._request_with_startup_retry(client,"PUT","/v1/attachments/file",
                params={"name": name}, content=data,
                headers={"Content-Type": mime})
            self._raise_for_status(sandbox,response)
            if progress:await progress(len(data))

    async def _put_attachment_chunks(self,sandbox:Sandbox,name:str,content,*,size:int,mime:str,
                                     progress=None)->dict:
        await self._resolve_endpoint(sandbox)
        upload_path="/v1/attachments/uploads/"+uuid.uuid4().hex
        issued_at=int(time.time());digest=hashlib.sha256();offset=0;pending=bytearray()
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=300,
                trust_env=False,transport=self.transport) as client:
            async def send_chunk(body):
                nonlocal offset
                response=await self._request_with_startup_retry(client,"PUT",
                    upload_path+"/chunks/"+str(offset),content=body,
                    headers={"Content-Type":mime})
                self._raise_for_status(sandbox,response)
                if response.json()!={"bytes":len(body),"offset":offset}:
                    raise RuntimeTransferError("runtime_attachment_chunk_receipt_mismatch")
                digest.update(body);offset+=len(body)
                if progress:await progress(offset)
            try:
                response=await self._request_with_startup_retry(client,"GET",
                    "/v1/attachments/uploads")
                self._raise_for_status(sandbox,response);epoch=response.json().get("epoch")
                if not isinstance(epoch,str) or len(epoch)!=32:
                    raise RuntimeTransferError("runtime_attachment_epoch_invalid")
                response=await self._request_with_startup_retry(client,"PUT",upload_path,
                    params={"name":name,"size":size,"issued_at":issued_at,"epoch":epoch})
                self._raise_for_status(sandbox,response);chunk_size=response.json().get("chunk_bytes")
                if not isinstance(chunk_size,int) or not 0<chunk_size<=PROJECT_UPLOAD_CHUNK_BYTES:
                    raise RuntimeTransferError("runtime_attachment_chunk_limit_invalid")
                async for part in content:
                    if offset+len(pending)+len(part)>size:
                        raise RuntimeTransferError("runtime_transfer_size_mismatch")
                    view=memoryview(part)
                    while view:
                        length=min(chunk_size-len(pending),len(view))
                        pending.extend(view[:length]);view=view[length:]
                        if len(pending)==chunk_size:
                            await send_chunk(bytes(pending));pending.clear()
                if pending:await send_chunk(bytes(pending))
                if offset!=size:raise RuntimeTransferError("runtime_transfer_size_mismatch")
                response=await self._request_with_startup_retry(client,"POST",
                    upload_path+"/commit",params={"sha256":digest.hexdigest()})
                self._raise_for_status(sandbox,response);result=response.json()
                if (result.get("path")!="/workspace/inbox/"+name
                        or result.get("bytes")!=size or result.get("sha256")!=digest.hexdigest()):
                    raise RuntimeTransferError("runtime_attachment_receipt_mismatch")
                return result
            finally:
                try:await client.delete(upload_path,timeout=5)
                except httpx.HTTPError:pass

    async def put_project_file(self, sandbox: Sandbox, path: str, data: bytes, mime: str) -> None:
        if len(data) > PROJECT_UPLOAD_CHUNK_BYTES:
            async def chunks():
                for offset in range(0, len(data), PROJECT_UPLOAD_CHUNK_BYTES):
                    yield data[offset:offset + PROJECT_UPLOAD_CHUNK_BYTES]
            return await self._put_project_chunks(sandbox, path, chunks(), size=len(data), mime=mime)
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url, headers={**sandbox.runtime_headers,**carrier()},
            timeout=300, trust_env=False,transport=self.transport) as client:
            response = await self._request_with_startup_retry(client,"PUT","/v1/project-files/file", params={"path": path,"size":len(data)},
                content=data,headers={"Content-Type": mime})
            self._raise_for_status(sandbox,response)

    async def put_project_file_stream(self, sandbox: Sandbox, path: str, content,
                                      *, size: int, mime: str) -> None:
        if size > PROJECT_UPLOAD_CHUNK_BYTES:
            return await self._put_project_chunks(sandbox, path, content, size=size, mime=mime)
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=300,
                trust_env=False,transport=self.transport) as client:
            request=(self._request_with_startup_retry(client,"PUT","/v1/project-files/file",
                params={"path":path,"size":size},content=content,
                headers={"Content-Type":mime,"Content-Length":str(size)})
                if isinstance(content,ReplayableObjectChunks) else
                client.put("/v1/project-files/file",params={"path":path,"size":size},content=content,
                    headers={"Content-Type":mime,"Content-Length":str(size)}))
            response=await request
            self._raise_for_status(sandbox,response)
            return response.json()

    async def _put_project_chunks(self, sandbox: Sandbox, path: str, content,
                                  *, size: int, mime: str) -> dict:
        await self._resolve_endpoint(sandbox)
        upload_path = "/v1/project-files/uploads/" + uuid.uuid4().hex
        issued_at = int(time.time())
        digest = hashlib.sha256(); offset = 0; pending = bytearray()
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers, **carrier()}, timeout=300,
                trust_env=False, transport=self.transport) as client:
            async def send_chunk(body):
                nonlocal offset
                response = await self._request_with_startup_retry(client, "PUT",
                    upload_path + "/chunks/" + str(offset), content=body,
                    headers={"Content-Type": mime})
                self._raise_for_status(sandbox, response)
                if response.json() != {"bytes": len(body), "offset": offset}:
                    raise RuntimeTransferError("runtime_upload_chunk_receipt_mismatch")
                digest.update(body); offset += len(body)
            try:
                response = await self._request_with_startup_retry(client, "GET",
                    "/v1/project-files/uploads")
                self._raise_for_status(sandbox, response)
                epoch = response.json().get("epoch")
                if not isinstance(epoch, str) or len(epoch) != 32:
                    raise RuntimeTransferError("runtime_upload_epoch_invalid")
                async with asyncio.timeout(60):
                    response = await self._request_with_startup_retry(client, "PUT", upload_path,
                        params={"path": path, "size": size, "issued_at": issued_at, "epoch": epoch})
                self._raise_for_status(sandbox, response)
                chunk_size = response.json().get("chunk_bytes")
                if not isinstance(chunk_size, int) or not 0 < chunk_size <= PROJECT_UPLOAD_CHUNK_BYTES:
                    raise RuntimeTransferError("runtime_upload_chunk_limit_invalid")
                async for part in content:
                    if offset + len(pending) + len(part) > size:
                        raise RuntimeTransferError("runtime_transfer_size_mismatch")
                    view = memoryview(part)
                    while view:
                        length = min(chunk_size - len(pending), len(view))
                        pending.extend(view[:length]); view = view[length:]
                        if len(pending) == chunk_size:
                            await send_chunk(bytes(pending)); pending.clear()
                if pending:
                    await send_chunk(bytes(pending))
                if offset != size:
                    raise RuntimeTransferError("runtime_transfer_size_mismatch")
                response = await self._request_with_startup_retry(client, "POST",
                    upload_path + "/commit", params={"sha256": digest.hexdigest()})
                self._raise_for_status(sandbox, response)
                result = response.json()
                if result.get("bytes") != size or result.get("sha256") != digest.hexdigest():
                    raise RuntimeTransferError("runtime_upload_receipt_mismatch")
                return result
            finally:
                # Abort is idempotent and leaves an already committed file intact.
                # Bound cleanup separately from the transfer timeout.
                try:
                    await client.delete(upload_path, timeout=5)
                except httpx.HTTPError:
                    pass

    async def reset_project_files(self, sandbox: Sandbox) -> None:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url, headers={**sandbox.runtime_headers,**carrier()},
            timeout=60, trust_env=False,transport=self.transport) as client:
            response = await self._request_with_startup_retry(
                client,"POST","/v1/project-files/reset")
            self._raise_for_status(sandbox,response)

    async def configure_projectfs(self,sandbox:Sandbox,*,turn_id:str,generation:int,
                                  entries:list[dict],cache_max_bytes:int,
                                  fetch_timeout_seconds:int=300,
                                  mount_timeout_seconds:int=10,
                                  fetch_concurrency:int=4,
                                  fetch_chunk_bytes:int=8*1024*1024)->ProjectFSConfiguration:
        """Configure a provider-neutral lazy view or return an explicit eager fallback."""
        await self._resolve_endpoint(sandbox)
        body={"turn_id":turn_id,"generation":generation,"entries":entries,
            "cache_max_bytes":cache_max_bytes,"fetch_timeout_seconds":fetch_timeout_seconds,
            "mount_timeout_seconds":mount_timeout_seconds,
            "fetch_concurrency":fetch_concurrency,"fetch_chunk_bytes":fetch_chunk_bytes}
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=60,
                trust_env=False,transport=self.transport) as client:
            response=await self._request_with_startup_retry(client,"POST",
                "/v1/projectfs/configure",json=body)
        if response.status_code==404:
            failure=ProjectFSFailure(ProjectFSErrorCode.UNSUPPORTED,
                "This Runtime does not support lazy Project File access",
                fallback_allowed=True)
            return ProjectFSConfiguration(False,failure=failure)
        detail=None;value=None
        try:
            value=response.json();detail=value.get("detail") if isinstance(value,dict) else None
        except (TypeError,ValueError):pass
        if response.status_code>=400:
            try:failure=ProjectFSFailure.from_mapping(detail if isinstance(detail,dict) else {})
            except (TypeError,ValueError):
                failure=ProjectFSFailure(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
                    "The Runtime returned an invalid lazy Project File response")
            if response.status_code==503 and failure.fallback_allowed:
                return ProjectFSConfiguration(False,failure=failure)
            raise ProjectFSError(failure)
        if (not isinstance(value,dict) or value.get("mounted") is not True
                or value.get("turn_id")!=turn_id or value.get("generation")!=generation
                or not isinstance(value.get("files"),int) or not isinstance(value.get("bytes"),int)):
            raise projectfs_error(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
                "The Runtime returned an invalid lazy Project File receipt")
        return ProjectFSConfiguration(True,files=value["files"],bytes=value["bytes"])

    async def disable_projectfs(self,sandbox:Sandbox)->bool:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=30,
                trust_env=False,transport=self.transport) as client:
            response=await self._request_with_startup_retry(client,"POST","/v1/projectfs/disable")
        if response.status_code==404:return False
        if response.status_code>=400:
            try:detail=response.json().get("detail")
            except (TypeError,ValueError):detail=None
            try:failure=ProjectFSFailure.from_mapping(detail if isinstance(detail,dict) else {})
            except (TypeError,ValueError):
                failure=ProjectFSFailure(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
                    "The Runtime could not disable lazy Project File access")
            raise ProjectFSError(failure)
        try:value=response.json()
        except ValueError:value={}
        if value!={"disabled":True}:
            raise projectfs_error(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
                "The Runtime returned an invalid Project File disable receipt")
        return True

    async def projectfs_status(self,sandbox:Sandbox)->dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=30,
                trust_env=False,transport=self.transport) as client:
            response=await self._request_with_startup_retry(client,"GET","/v1/projectfs/status")
        if response.status_code==404:return {"active":False}
        self._raise_for_status(sandbox,response);value=response.json()
        if not isinstance(value,dict) or value.get("active") not in {True,False}:
            raise projectfs_error(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
                "The Runtime returned an invalid Project File status receipt")
        return value

    async def seal_projectfs(self,sandbox:Sandbox)->list[dict]:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=300,
                trust_env=False,transport=self.transport) as client:
            response=await self._request_with_startup_retry(client,"POST","/v1/projectfs/seal")
        if response.status_code==404:return []
        self._raise_for_status(sandbox,response);value=response.json()
        if not isinstance(value,dict) or not isinstance(value.get("items"),list):
            raise projectfs_error(ProjectFSErrorCode.PUBLISH_UNAVAILABLE,
                "The Runtime returned an invalid Project File seal receipt")
        return value["items"]

    async def projectfs_publishes(self,sandbox:Sandbox)->list[dict]:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=60,
                trust_env=False,transport=self.transport) as client:
            response=await self._request_with_startup_retry(client,"GET","/v1/projectfs/publishes")
        if response.status_code==404:return []
        self._raise_for_status(sandbox,response);value=response.json()
        if not isinstance(value,dict) or not isinstance(value.get("items"),list):
            raise projectfs_error(ProjectFSErrorCode.PUBLISH_UNAVAILABLE,
                "The Runtime returned an invalid staged Project File manifest")
        return value["items"]

    async def projectfs_publish_content(self,sandbox:Sandbox,publish_id:str,*,
                                        maximum:int)->StagedRuntimeObject:
        return await self._download(sandbox,
            f"/v1/projectfs/publishes/{publish_id}/content",maximum=maximum,
            error_code="projectfs_publish_too_large")

    async def acknowledge_projectfs_publish(self,sandbox:Sandbox,publish_id:str,
                                            digest:str)->dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=60,
                trust_env=False,transport=self.transport) as client:
            response=await self._request_with_startup_retry(client,"POST",
                f"/v1/projectfs/publishes/{publish_id}/ack",json={"sha256":digest})
        self._raise_for_status(sandbox,response);value=response.json()
        if not isinstance(value,dict) or value.get("acknowledged") is not True:
            raise projectfs_error(ProjectFSErrorCode.PUBLISH_UNAVAILABLE,
                "The Runtime returned an invalid Project File acknowledgement")
        return value

    async def project_file_manifest(self, sandbox: Sandbox) -> dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
            headers={**sandbox.runtime_headers, **carrier()}, timeout=300,
            trust_env=False, transport=self.transport) as client:
            response = await self._request_with_startup_retry(
                client,"GET","/v1/project-files/manifest")
            self._raise_for_status(sandbox,response)
            return response.json()

    async def delete_project_file(self,sandbox:Sandbox,path:str)->dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=60,
                trust_env=False,transport=self.transport) as client:
            response=await self._request_with_startup_retry(client,"DELETE",
                "/v1/project-files/file",params={"path":path})
            self._raise_for_status(sandbox,response);return response.json()

    async def managed_project_file(self, sandbox: Sandbox, path: str, *,
                                   maximum: int) -> StagedRuntimeObject:
        return await self._download(sandbox, "/v1/project-files/file", params={"path": path},
            maximum=maximum, error_code="artifact_too_large")

    async def preserve_project_files(self, sandbox: Sandbox, paths: list[str], destination: str) -> dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
            headers={**sandbox.runtime_headers, **carrier()}, timeout=300, trust_env=False,
            transport=self.transport) as client:
            response = await self._request_with_startup_retry(client,"POST",
                "/v1/project-files/preserve",
                json={"paths": paths, "destination": destination})
            self._raise_for_status(sandbox,response)
            return response.json()

    async def run(self, sandbox: Sandbox, *, message: str, attachments: list[Attachment], native_thread_id: str, reasoning_effort: str,
                  execution_id: str = "legacy", input_id: str = "initial", after_sequence: int = 0,
                  request_title: bool = False) -> AsyncIterator[RuntimeEvent | RuntimeResult]:
        body = {"message": message, "attachments": [item.model_dump(mode="json") for item in attachments],
                "native_thread_id": native_thread_id, "reasoning_effort": reasoning_effort,
                "execution_id": execution_id, "input_id": input_id, "after_sequence": after_sequence}
        if request_title:
            body["request_title"] = True
        async for value in self._execution_stream(sandbox, execution_id, after_sequence, body=body):
            yield value

    async def start_execution(self, sandbox: Sandbox, *, message: str,
                              attachments: list[Attachment], native_thread_id: str,
                              reasoning_effort: str, execution_id: str,
                              input_id: str = "initial") -> dict:
        await self._resolve_endpoint(sandbox)
        body = {"message":message,"attachments":[item.model_dump(mode="json") for item in attachments],
            "native_thread_id":native_thread_id,"reasoning_effort":reasoning_effort,
            "execution_id":execution_id,"input_id":input_id,"after_sequence":0}
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
            headers={**sandbox.runtime_headers,**carrier()},timeout=30,trust_env=False,
            transport=self.transport) as client:
            response=await client.post("/v1/executions/start",json=body)
            self._raise_for_status(sandbox,response);return response.json()

    async def _execution_stream(self, sandbox: Sandbox, execution_id: str, after_sequence: int,
                                *, body: dict | None = None):
        cursor = after_sequence
        async with AsyncExitStack() as clients:
            for attempt in range(self.reattach_attempts):
                try:
                    # Re-resolve stale routing on the same handle, including its
                    # scoped port headers. Never move a retry to another execution.
                    await self._resolve_endpoint(sandbox,force_refresh=attempt>0)
                    await clients.aclose()
                    client=await clients.enter_async_context(observed_async_client(
                        'sandbox-runtime',base_url=sandbox.runtime_url,
                        headers={**sandbox.runtime_headers,**carrier()},timeout=self.timeout,
                        trust_env=False,transport=self.transport))
                    # A lost POST reply is an unknown submission. Every retry only reads
                    # the same execution; it must never start another Harness invocation.
                    method = "POST" if attempt == 0 and body is not None else "GET"
                    path = "/v1/turns" if method == "POST" else f"/v1/executions/{execution_id}/events"
                    kwargs = {"json": body} if method == "POST" else {"params": {"after": cursor}}
                    async with (
                        client.stream(method, path, **kwargs) as response,
                        aclosing(response.aiter_bytes()) as chunks,
                        aclosing(_ndjson_lines(chunks)) as lines,
                    ):
                        self._raise_for_status(sandbox,response)
                        async for line in lines:
                            if not line:
                                continue
                            try:
                                reason = "runtime_frame_json_invalid"
                                value = json.loads(line.decode("utf-8"))
                                reason = "runtime_frame_schema_invalid"
                                if not isinstance(value, dict):
                                    raise ValueError
                                if value.get("type") == "heartbeat":
                                    continue
                                sequence = value.get("runtime_sequence")
                                if type(sequence) is not int or sequence < 1:
                                    raise ValueError
                                if sequence <= cursor:
                                    continue
                                # Never accept a later event or terminal receipt over a gap.
                                if sequence != cursor + 1:
                                    reason = "runtime_frame_sequence_gap"
                                    raise ValueError
                                terminal = value.get("type") == "result"
                                if terminal:
                                    frame = RuntimeResult.model_validate(
                                        {**value["result"], "runtime_sequence": sequence})
                                else:
                                    frame = RuntimeEvent.model_validate(value)
                            except (KeyError, TypeError, ValueError):
                                event("runtime.frame.invalid", level=logging.WARNING, execution_id=execution_id,
                                      runtime_sequence=cursor, reason=reason)
                                raise httpx.RemoteProtocolError(reason) from None
                            yield frame
                            if terminal:
                                return
                            cursor = sequence
                    # The final frame may already have been consumed by a prior Broker.
                    status = await client.get(f"/v1/executions/{execution_id}")
                    if status.status_code == 200:
                        try:
                            snapshot = status.json()
                            if not isinstance(snapshot, dict):
                                raise ValueError
                            last = snapshot.get("last_sequence")
                            if (snapshot.get("result") is not None and type(last) is int
                                    and last == cursor and cursor > 0):
                                result = RuntimeResult.model_validate(
                                    {**snapshot["result"], "runtime_sequence": cursor})
                            else:
                                result = None
                        except (TypeError, ValueError) as exc:
                            raise httpx.RemoteProtocolError("Invalid Runtime status receipt") from exc
                        if result is not None:
                            yield result
                            return
                except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in {404, 408, 429, 500, 502, 503, 504}:
                        raise
                    status_code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                    event("runtime.transport.interrupted",level=logging.WARNING,execution_id=execution_id,
                        attempt=attempt,runtime_sequence=cursor,exc=exc,
                        **{'http.response.status_code':status_code})
                    logger.warning("Runtime transport interrupted execution=%s cursor=%s attempt=%s error=%s",
                        execution_id, cursor, attempt + 1, type(exc).__name__)
                if attempt < self.reattach_attempts - 1:
                    event("runtime.stream.reattach",level=logging.WARNING,execution_id=execution_id,attempt=attempt,runtime_sequence=cursor)
                    logger.warning("Reattaching runtime stream execution=%s cursor=%s attempt=%s",
                        execution_id, cursor, attempt + 1)
                    await asyncio.sleep(min(0.5 * (2 ** attempt), self.reattach_max_delay_seconds))
        raise RuntimeStreamInterrupted("Runtime connection ended without a result; reattachment exhausted")

    @observed("runtime.input")
    async def append_input(self, sandbox: Sandbox, *, message: str, attachments: list[Attachment], reasoning_effort: str,
                           execution_id: str = "legacy", input_id: str = "initial") -> str:
        await self._resolve_endpoint(sandbox)
        body = {"message": message, "attachments": [item.model_dump(mode="json") for item in attachments],
                "native_thread_id": "", "reasoning_effort": reasoning_effort,
                "execution_id": execution_id, "input_id": input_id}
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url, headers={**sandbox.runtime_headers,**carrier()},
            timeout=20, trust_env=False) as client:
            response = await client.post("/v1/inputs", json=body)
            if response.status_code == 409:
                return ""
            self._raise_for_status(sandbox,response)
            value = response.json()
            if not value.get("accepted"):
                return ""
            return {"codex": "native_steer", "claude": "native_stream",
                "deepseek": "native_safe_point"}[sandbox.harness.value]

    async def execution_status(self, sandbox: Sandbox, execution_id: str) -> dict | None:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url, headers={**sandbox.runtime_headers,**carrier()},
            timeout=20, trust_env=False,transport=self.transport) as client:
            response = await client.get("/v1/executions/" + execution_id)
            if response.status_code == 404:
                return None
            self._raise_for_status(sandbox,response)
            return response.json()

    async def acknowledge_execution(self,sandbox:Sandbox,execution_id:str,sequence:int)->None:
        if sequence<=0:return
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=20,trust_env=False,
                transport=self.transport) as client:
            response=await client.post(f'/v1/executions/{execution_id}/ack',
                json={'committed_sequence':sequence})
            self._raise_for_status(sandbox,response)

    @observed("runtime.interaction")
    async def respond_interaction(self, sandbox: Sandbox, interaction_id: str,
                                  response_value: dict) -> bool | None:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url, headers={**sandbox.runtime_headers,**carrier()},
            timeout=20, trust_env=False) as client:
            response = await client.post(f"/v1/interactions/{interaction_id}", json=response_value)
            if response.status_code == 409:
                try:detail=response.json().get("detail")
                except ValueError:detail=""
                if detail=="interaction_delivery_unknown":return None
                return False
            self._raise_for_status(sandbox,response)
            return bool(response.json().get("accepted"))

    async def background_jobs(self, sandbox: Sandbox) -> list[dict]:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url, headers={**sandbox.runtime_headers,**carrier()},
            timeout=20, trust_env=False) as client:
            response = await client.get("/v1/background-jobs")
            self._raise_for_status(sandbox,response)
            return response.json()["items"]

    async def cancel_background_job(self, sandbox: Sandbox, job_id: str) -> dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url, headers={**sandbox.runtime_headers,**carrier()},
            timeout=20, trust_env=False) as client:
            response = await client.post(f"/v1/background-jobs/{job_id}/cancel")
            if response.status_code == 404:
                raise KeyError("background_job_not_found")
            self._raise_for_status(sandbox,response)
            return response.json()

    async def stop_background_service(self, sandbox: Sandbox, job_id: str) -> dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url, headers={**sandbox.runtime_headers,**carrier()},
            timeout=20, trust_env=False) as client:
            response = await client.post(f"/v1/background-jobs/{job_id}/stop")
            if response.status_code == 404:
                raise KeyError("background_job_not_found")
            self._raise_for_status(sandbox,response)
            return response.json()

    async def inspect_overview(self, sandbox: Sandbox) -> dict:
        return await self._inspect_json(sandbox, "/v1/inspect/overview")

    async def inspect_files(self, sandbox: Sandbox, path: str, depth: int = 1) -> dict:
        return await self._inspect_json(sandbox, "/v1/inspect/files",
            params={"path": path, "depth": depth})

    async def inspect_processes(self, sandbox: Sandbox) -> dict:
        return await self._inspect_json(sandbox, "/v1/inspect/processes")

    async def stop_inspect_process(self, sandbox: Sandbox, pid: int) -> dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
            headers={**sandbox.runtime_headers, **carrier()}, timeout=20, trust_env=False) as client:
            response = await client.post(f"/v1/inspect/processes/{pid}/stop")
            self._raise_for_status(sandbox,response)
            return response.json()

    async def inspect_ports(self, sandbox: Sandbox) -> dict:
        return await self._inspect_json(sandbox, "/v1/inspect/ports")

    async def create_terminal(self, sandbox: Sandbox, *, cwd: str,
                              command: str) -> dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers, **carrier()}, timeout=20,
                trust_env=False, transport=self.transport) as client:
            response = await client.post("/v1/pty",
                json={"cwd": cwd, "command": command})
            self._raise_for_status(sandbox, response)
            return response.json()

    async def terminal_status(self, sandbox: Sandbox,
                              session_id: str) -> dict | None:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers, **carrier()}, timeout=20,
                trust_env=False, transport=self.transport) as client:
            response = await client.get(f"/v1/pty/{session_id}")
            if response.status_code == 404:
                return None
            self._raise_for_status(sandbox, response)
            return response.json()

    async def delete_terminal(self, sandbox: Sandbox, session_id: str) -> bool:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers, **carrier()}, timeout=20,
                trust_env=False, transport=self.transport) as client:
            response = await client.delete(f"/v1/pty/{session_id}")
            if response.status_code == 404:
                return False
            self._raise_for_status(sandbox, response)
            return True

    async def terminal_endpoint(self, sandbox: Sandbox, session_id: str, *,
                                since: int) -> tuple[str, dict[str, str]]:
        await self._resolve_endpoint(sandbox)
        endpoint = sandbox.runtime_url
        websocket_base = ("wss://" if endpoint.startswith("https://") else "ws://")
        websocket_base += endpoint.split("://", 1)[1]
        url = urljoin(websocket_base.rstrip("/") + "/",
            f"v1/pty/{session_id}/ws")
        return url + "?since=" + str(max(0, since)), dict(sandbox.runtime_headers)

    async def inspect_file(self, sandbox: Sandbox, path: str) -> tuple[bytes, str]:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
            headers={**sandbox.runtime_headers, **carrier()}, timeout=30, trust_env=False) as client:
            response = await client.get("/v1/inspect/file", params={"path": path})
            self._raise_for_status(sandbox,response)
            return response.content, response.headers.get("content-type", "application/octet-stream")

    async def write_inspect_file(self, sandbox: Sandbox, path: str, data: bytes,
                                 mime: str = "text/plain") -> dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
            headers={**sandbox.runtime_headers, **carrier()}, timeout=30, trust_env=False) as client:
            response = await client.put("/v1/inspect/file", params={"path": path}, content=data,
                headers={"Content-Type": mime})
            self._raise_for_status(sandbox,response)
            return response.json()

    async def _inspect_json(self, sandbox: Sandbox, path: str, *, params: dict | None = None) -> dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
            headers={**sandbox.runtime_headers, **carrier()}, timeout=20, trust_env=False) as client:
            response = await client.get(path, params=params)
            self._raise_for_status(sandbox,response)
            return response.json()

    async def resume(self, sandbox: Sandbox, execution_id: str, after_sequence: int) -> AsyncIterator[RuntimeEvent | RuntimeResult]:
        async for value in self._execution_stream(sandbox, execution_id, after_sequence):
            yield value

    @observed("workspace.checkpoint")
    async def checkpoint(self, sandbox: Sandbox, *, maximum: int, base=None, progress=None,
                         scope: AsyncExitStack | None = None) -> StagedRuntimeObject:
        if maximum <= 8 * 1024 * 1024:
            return await self._download(sandbox, "/v1/checkpoint", maximum=maximum,
                error_code="checkpoint_too_large")
        snapshot_id = uuid.uuid4().hex
        path = "/v1/checkpoint/snapshots/" + snapshot_id
        discard = True
        try:
            async with asyncio.timeout(self.checkpoint_download_timeout_seconds):
                try:
                    response = await self._checkpoint_snapshot_request(sandbox, "POST", path)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 413:
                        raise RuntimeTransferError("checkpoint_too_large") from exc
                    if exc.response.status_code != 404:
                        raise
                    discard = False
                    return await self._download(sandbox, "/v1/checkpoint", maximum=maximum,
                        error_code="checkpoint_too_large")
                try:
                    metadata = response.json()
                except ValueError as exc:
                    raise RuntimeTransferError("checkpoint_snapshot_manifest_invalid") from exc
                if not isinstance(metadata,dict):
                    raise RuntimeTransferError("checkpoint_snapshot_manifest_invalid")
                size = metadata.get("size")
                digest = metadata.get("sha256")
                chunk_bytes = metadata.get("chunk_bytes")
                if (metadata.get("snapshot_id") != snapshot_id or type(size) is not int
                        or size < 0 or not re.fullmatch(r"[0-9a-f]{64}", str(digest or ""))
                        or type(chunk_bytes) is not int or not 0 < chunk_bytes <= 1024 * 1024):
                    raise RuntimeTransferError("checkpoint_snapshot_manifest_invalid")
                if size > maximum:
                    raise RuntimeTransferError("checkpoint_too_large")
                result = await self._checkpoint_snapshot_download(sandbox, path,
                    size=size,digest=digest,chunk_bytes=chunk_bytes,
                    blocks=metadata.get("block_sha256"),base=base,progress=progress)
                if scope is not None:
                    scope.push_async_callback(self._discard_snapshot,sandbox,path)
                    discard=False
                    return StagedRuntimeObject(result.path,size,digest,result.content_type,
                                               snapshot_id,result.reused_bytes)
                return result
        finally:
            if discard:
                await self._discard_snapshot(sandbox,path)

    async def _discard_snapshot(self,sandbox,path):
        try:
            await self._checkpoint_snapshot_request(sandbox, "DELETE", path,timeout_seconds=10)
        except Exception:
            event("runtime.checkpoint_snapshot.cleanup_failed",level=logging.WARNING,
                  sandbox_id=sandbox.id,reason="snapshot_cleanup_unavailable")

    async def _checkpoint_snapshot_request(self,sandbox:Sandbox,method:str,path:str,
                                           *,timeout_seconds:int=300)->httpx.Response:
        for attempt in range(self.request_retry_attempts):
            await self._resolve_endpoint(sandbox,force_refresh=attempt>0)
            try:
                async with observed_async_client("sandbox-runtime",base_url=sandbox.runtime_url,
                        headers={**sandbox.runtime_headers,**carrier()},
                        timeout=httpx.Timeout(timeout_seconds,connect=min(10,timeout_seconds)),
                        trust_env=False,transport=self.transport) as client:
                    response=await client.request(method,path)
                    if response.status_code in {401,403} and self.backend is not None:
                        self._endpoint_refresh.add(sandbox.id)
                    if response.status_code not in {401,403,408,429,500,502,503,504}:
                        self._raise_for_status(sandbox,response)
                        return response
                    if attempt==self.request_retry_attempts-1:
                        self._raise_for_status(sandbox,response)
            except (httpx.TimeoutException,httpx.TransportError):
                if attempt==self.request_retry_attempts-1:raise
                if self.backend is not None:self._endpoint_refresh.add(sandbox.id)
            await asyncio.sleep(self._request_retry_delay(attempt))
        raise RuntimeError("checkpoint_snapshot_request_exhausted")

    async def _checkpoint_snapshot_download(self,sandbox:Sandbox,path:str,*,
                                            size:int,digest:str,chunk_bytes:int,
                                            blocks=None,base=None,progress=None)->StagedRuntimeObject:
        _reap_stale_downloads(self.staging_root)
        with NamedTemporaryFile(dir=self.staging_root,
                prefix=f".runtime-download-{os.getpid()}-{self.process_start}-",
                delete=False) as stream:
            temporary=Path(stream.name)
            try:
                os.ftruncate(stream.fileno(),size)
                async def stage(offset,data):
                    # A cancelled timeout must not leave a pooled thread writing
                    # through a descriptor that has been closed or reused.
                    def write():
                        written=0
                        while written<len(data):
                            count=os.pwrite(stream.fileno(),memoryview(data)[written:],offset+written)
                            if count<=0:
                                raise RuntimeTransferError("checkpoint_snapshot_write_failed")
                            written+=count
                        return True
                    task=asyncio.create_task(asyncio.to_thread(write))
                    try:
                        return await asyncio.shield(task)
                    except asyncio.CancelledError:
                        await asyncio.gather(task,return_exceptions=True)
                        raise

                reused=set()
                done=0
                if progress:
                    await progress(0,size)
                # Only use a prior object selected by the Host for this Thread.
                # A Runtime-supplied digest is never a storage lookup key.
                if (base is not None and size>=8*1024*1024 and chunk_bytes==1024*1024
                        and isinstance(blocks,list) and len(blocks)==(size+chunk_bytes-1)//chunk_bytes
                        and len(blocks)<=4096 and all(isinstance(x,str) and
                        re.fullmatch(r"[0-9a-f]{64}",x) for x in blocks)):
                    try:
                        async with asyncio.timeout(min(4,self.checkpoint_download_timeout_seconds/4)):
                            # Locate a matching target even if its archive offset changed.
                            # Consume each offset once; repeated hashes never amplify writes.
                            targets={}
                            for position,expected in enumerate(blocks):
                                targets.setdefault(expected,[]).append(position*chunk_bytes)
                            index=0
                            async for block in base:
                                if index>=min(4096,len(blocks)+8) or not block:break
                                signature=await asyncio.to_thread(lambda: hashlib.sha256(block).hexdigest())
                                matches=targets.get(signature)
                                if matches:
                                    offset=matches.pop()
                                    if len(block)==min(chunk_bytes,size-offset):
                                        await stage(offset,block)
                                        reused.add(offset)
                                        done+=len(block)
                                index+=1
                                if len(block)!=chunk_bytes or (index>=8 and not reused):
                                    break
                    except Exception:
                        # Every retained range was independently verified. Missing ranges
                        # are fetched from the immutable snapshot as on a cold download.
                        event("runtime.checkpoint.base_unavailable",reason="base_read_failed")
                reused_bytes=done
                offsets=(start for start in range(0,size,chunk_bytes) if start not in reused)
                progress_lock=asyncio.Lock()
                last_report=0

                async def fetch(start:int,client,pool):
                    end=min(start+chunk_bytes,size)-1
                    expected_range=f"bytes {start}-{end}/{size}"
                    for attempt in range(self.request_retry_attempts):
                        try:
                            async with asyncio.timeout(60):
                                if attempt:
                                    await self._resolve_endpoint(sandbox,force_refresh=True)
                                    await pool.aclose()
                                    client=await pool.enter_async_context(new_client())
                                async with client.stream("GET",path,headers={
                                        "Range":f"bytes={start}-{end}"}) as response:
                                    if response.status_code in {401,403,408,429,500,502,503,504}:
                                        self._raise_for_status(sandbox,response)
                                    if (response.status_code!=206
                                            or response.headers.get("content-range")!=expected_range
                                            or response.headers.get("x-checkpoint-sha256")!=digest):
                                        raise RuntimeTransferError("checkpoint_snapshot_range_invalid")
                                    body=bytearray()
                                    async for chunk in response.aiter_raw():
                                        if len(body)+len(chunk)>end-start+1:
                                            raise RuntimeTransferError("checkpoint_snapshot_range_invalid")
                                        body.extend(chunk)
                                    if len(body)!=end-start+1:
                                        raise RuntimeTransferError("checkpoint_snapshot_range_invalid")
                                    await stage(start,body)
                                    return client
                        except (httpx.TimeoutException,httpx.TransportError,TimeoutError,
                                httpx.HTTPStatusError):
                            if attempt==self.request_retry_attempts-1:raise
                            if self.backend is not None:self._endpoint_refresh.add(sandbox.id)
                            await asyncio.sleep(self._request_retry_delay(attempt))

                def new_client():
                    return observed_async_client("sandbox-runtime",base_url=sandbox.runtime_url,
                        headers={**sandbox.runtime_headers,**carrier()},
                        timeout=httpx.Timeout(30,connect=10),trust_env=False,transport=self.transport)

                async def worker()->None:
                    nonlocal done,last_report
                    async with AsyncExitStack() as pool:
                        client=await pool.enter_async_context(new_client())
                        for start in offsets:
                            client=await fetch(start,client,pool)
                            done+=min(chunk_bytes,size-start)
                            if progress and done-last_report>=max(8*1024*1024,size//8):
                                async with progress_lock:
                                    if done-last_report>=max(8*1024*1024,size//8) and done<size:
                                        last_report=done
                                        await progress(done,size)

                tasks=[asyncio.create_task(worker()) for _ in range(
                    min(self.checkpoint_download_concurrency,
                        max(1,(size+chunk_bytes-1)//chunk_bytes)))]
                try:
                    async with asyncio.timeout(self.checkpoint_download_timeout_seconds):
                        await asyncio.gather(*tasks)
                except BaseException:
                    for task in tasks:task.cancel()
                    await asyncio.gather(*tasks,return_exceptions=True)
                    raise
                await asyncio.to_thread(os.fsync,stream.fileno())
                with temporary.open("rb") as verified:
                    actual=await asyncio.to_thread(hashlib.file_digest,verified,"sha256")
                if actual.hexdigest()!=digest:
                    raise RuntimeTransferError("checkpoint_snapshot_digest_mismatch")
                if progress:
                    await progress(size,size)
                event("runtime.checkpoint.transfer",bytes=size,count=len(reused),
                      response_bytes=size-reused_bytes)
                return StagedRuntimeObject(path=temporary,size=size,sha256=digest,
                    content_type="application/x-tar",reused_bytes=reused_bytes)
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise

    async def artifacts(self, sandbox: Sandbox, expected_batch_id: str) -> list[dict]:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url, headers={**sandbox.runtime_headers,**carrier()},
            timeout=60, trust_env=False, transport=self.transport) as client:
            response = await client.get("/v1/artifacts")
            if response.status_code == 413:
                try:
                    detail = response.json().get("detail")
                except (ValueError, AttributeError):
                    detail = ""
                if detail == "artifact_count_limit_exceeded":
                    raise RuntimeTransferError("artifact_count_limit_exceeded")
            self._raise_for_status(sandbox,response)
            value = response.json()
            if value.get("batch_id") != expected_batch_id:
                raise ValueError("Runtime output batch does not belong to this Turn")
            if value.get("truncated") is not False:
                raise RuntimeTransferError("artifact_count_limit_exceeded")
            if not isinstance(value.get("items"), list) or len(value["items"]) > 50_000:
                raise RuntimeTransferError("artifact_count_limit_exceeded")
            return value["items"]

    @observed("artifact.download")
    async def artifact(self, sandbox: Sandbox, path: str, *, maximum: int) -> StagedRuntimeObject:
        return await self._download(sandbox, "/v1/artifacts/file", params={"path": path},
            maximum=maximum, error_code="artifact_too_large")

    async def cleanup_artifact_source(self,sandbox:Sandbox,*,output_path:str,
            output_sha256:str,source_path:str,source_sha256:str)->dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
                headers={**sandbox.runtime_headers,**carrier()},timeout=60,
                trust_env=False,transport=self.transport) as client:
            response=await self._request_with_startup_retry(client,"POST",
                "/v1/artifacts/cleanup-source",json={"output_path":output_path,
                    "output_sha256":output_sha256,"source_path":source_path,
                    "source_sha256":source_sha256})
            self._raise_for_status(sandbox,response);return response.json()

    async def media_render(self,sandbox:Sandbox,value:dict)->dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,
            headers={**sandbox.runtime_headers,**carrier()},timeout=None,trust_env=False,
            transport=self.transport) as client:
            response=await client.post('/v1/operations/media-render',json=value)
            self._raise_for_status(sandbox,response);return response.json()

    async def diagnostics(self, sandbox: Sandbox, after: int = 0) -> dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url,headers={**sandbox.runtime_headers,**carrier()},
            timeout=5,trust_env=False) as client:
            response=await client.get("/v1/diagnostics",params={"after":after,"limit":500})
            self._raise_for_status(sandbox,response)
            if len(response.content)>4*1024*1024:raise ValueError("telemetry_snapshot_too_large")
            return response.json()

    @observed("runtime.cancel")
    async def cancel(self, sandbox: Sandbox) -> dict:
        await self._resolve_endpoint(sandbox)
        async with observed_async_client('sandbox-runtime',base_url=sandbox.runtime_url, headers={**sandbox.runtime_headers,**carrier()}, timeout=10, trust_env=False) as client:
            response = await client.post("/v1/cancel")
            self._raise_for_status(sandbox,response)
            return response.json()
