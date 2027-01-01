from __future__ import annotations

import asyncio
import hashlib
import io
import ipaddress
import os
import random
import re
import socket
import shutil
import tarfile
import time
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

import httpx
import av

from sandbox_harness.common.catalog.media_catalog import (MediaCatalog)
from sandbox_harness.common.artifacts.artifact_gateway import (MimeRegistry)
from sandbox_harness.common.contracts.media_provider import (DownloadedMedia, ProviderResult,
    MediaCancellationRequested,MediaProviderCapacityWait)
from sandbox_harness.common.contracts.public_errors import (external_error_detail)
from sandbox_harness.services.media_worker.image_decompose_provider import (ImageDecomposeProvider)
from sandbox_harness.services.media_worker.pixverse_video import (PixVerseV7Provider)
from sandbox_harness.services.media_worker.media_errors import (classify_provider_error,provider_error_detail)
from sandbox_harness.services.media_worker.media_reference_publisher import (MediaReferencePreparationError, MediaReferencePublisher)
from sandbox_harness.services.media_worker.minimax_voice import (MiniMaxVoiceCloneError, MiniMaxVoiceClonePending, MiniMaxVoiceClones)
from sandbox_harness.common.observability.observability import (add_link, business_metric, event, operation)
from sandbox_harness.common.observability.http import (observed_async_client)
from sandbox_harness.common.storage.objects import (ObjectStore, S3ObjectStore)
from sandbox_harness.common.security.network import (normalize_host, public_address)
from sandbox_harness.common.process.identity import (_process_start)
from sandbox_harness.common.storage.directories import (ensure_private_directory)


async def _poll_window(job, period, timeout):
    """Reclaiming an accepted job must not restart its fast polling window."""
    started = job.get("provider_started_at")
    if isinstance(started, str):
        started = datetime.fromisoformat(started)
    if isinstance(started, datetime):
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        elapsed = max(0, (datetime.now(timezone.utc) - started).total_seconds())
    else:
        elapsed = 0
    remaining = max(0, timeout - elapsed)
    deadline = time.monotonic() + remaining
    # A late observation may still find a terminal result.
    attempts = max(1, int(remaining / period))
    for index in range(attempts):
        if index and time.monotonic() >= deadline:
            break
        await asyncio.sleep(period)
        last = index + 1 == attempts or time.monotonic() >= deadline
        yield last
        if last:
            break


def _receipt(response) -> dict:
    try:
        body = response.json()
    except (TypeError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def _handle(value) -> str:
    if type(value) is int and value > 0:
        value = str(value)
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}", value):
        return value
    return ""


def _mismatched(body, expected, *fields):
    return any(field in body and _handle(body[field]) != expected for field in fields)


def _unresolved(handle=""):
    return ProviderResult("unknown", provider_job_id=handle, error_code=(
        "provider_result_unresolved" if handle else "provider_submission_outcome_unknown"))


def _url(value):
    return value if isinstance(value, str) and value.startswith(("https://", "http://")) else ""


class RangeNotSupported(Exception):
    """The output server advertised ranges but returned the complete entity."""


class MediaWorker:
    """Durable media executor for the real, probed Provider protocols."""

    def __init__(self, settings, store, objects: ObjectStore | S3ObjectStore, catalog: MediaCatalog,
                 *, external_providers=None):
        self.settings = settings
        self.store = store
        self.objects = objects
        self.catalog = catalog or MediaCatalog()
        self.external_providers=(external_providers if external_providers is not None else
            {"image_layered_http":ImageDecomposeProvider(settings,objects)})
        self.owner = "media-worker-" + uuid.uuid4().hex
        self.reference_publisher = MediaReferencePublisher(settings, store, objects, self.owner)
        if external_providers is None:
            self.external_providers["pixverse_v7_video"] = PixVerseV7Provider(
                settings, self.catalog, self.reference_publisher, self._reference_url, self._download)
        self.voice_clones = MiniMaxVoiceClones(settings, store, objects, self.owner)
        self.stop_event = asyncio.Event()
        self.concurrency = getattr(settings, "media_worker_concurrency", 6)
        self.output_connections = asyncio.Semaphore(min(12, max(1, self.concurrency)))
        self.tripo_concurrency = getattr(settings, "tripo_worker_concurrency", 2)
        self.audio_concurrency = getattr(settings, "audio_worker_concurrency", 6)
        self.lease_seconds=getattr(settings,"media_job_lease_seconds",60)
        self.reconciliation_interval=getattr(settings,"media_reconciliation_interval_seconds",3600)
        data_root=Path(getattr(settings,"data_root",Path.cwd()/".data"))
        self.staging_root=(data_root/"tmp"/"provider-outputs").resolve()
        self.process_start=_process_start(os.getpid()) or "unknown"

    def _prepare_staging(self)->None:
        ensure_private_directory(self.staging_root,boundary=self.staging_root.parent)
        for path in self.staging_root.glob(".provider-output-*-*-*"):
            parts=path.name.split("-",4)
            try:pid=int(parts[2]);started=parts[3]
            except (ValueError,IndexError):continue
            if _process_start(pid)!=started:path.unlink(missing_ok=True)

    @property
    def stage_prefix(self):return f".provider-output-{os.getpid()}-{self.process_start}-"

    async def _claim_jobs(self,*args,**kwargs):
        return await self.store.claim_media_jobs(*args,**kwargs,
            reconciliation_interval_seconds=self.reconciliation_interval)

    async def run(self) -> None:
        active: set[asyncio.Task] = set()
        tripo_active: set[asyncio.Task] = set()
        audio_active: set[asyncio.Task] = set()
        try:
            while not self.stop_event.is_set():
                finished = {task for task in active if task.done()}
                active.difference_update(finished)
                tripo_active.difference_update(finished)
                audio_active.difference_update(finished)
                for task in finished:
                    if not task.cancelled() and task.exception():
                        event("media.worker.task_failed", level=40,
                            exc=task.exception())
                tripo_available = min(self.tripo_concurrency - len(tripo_active),
                    max(0, self.concurrency - len(active)))
                if tripo_available > 0:
                    jobs = await self._claim_jobs(self.owner, limit=tripo_available,
                        adapter="tripo_v3",lease_seconds=self.lease_seconds)
                    for job in jobs:
                        task = asyncio.create_task(self.process(job), name="media-job-" + job["id"])
                        active.add(task); tripo_active.add(task)
                audio_available = min(self.audio_concurrency - len(audio_active),
                    max(0, self.concurrency - len(active)))
                if audio_available > 0:
                    jobs = await self._claim_jobs(self.owner, limit=audio_available,
                        adapter="minimax_t2a", has_provider_job=True,lease_seconds=self.lease_seconds)
                    for job in jobs:
                        task = asyncio.create_task(self.process(job), name="media-job-" + job["id"])
                        active.add(task); audio_active.add(task)
                    audio_available -= len(jobs)
                if audio_available > 0:
                    outstanding = await self.store.count_media_provider_jobs("minimax_t2a")
                    submit_available = min(audio_available,
                        max(0, self.audio_concurrency - outstanding))
                    if submit_available > 0:
                        jobs = await self._claim_jobs(self.owner, limit=submit_available,
                            adapter="minimax_t2a", has_provider_job=False,lease_seconds=self.lease_seconds)
                        for job in jobs:
                            task = asyncio.create_task(self.process(job), name="media-job-" + job["id"])
                            active.add(task); audio_active.add(task)
                available = self.concurrency - len(active)
                if available > 0:
                    jobs = await self._claim_jobs(self.owner, limit=available,
                        exclude_adapters={"tripo_v3", "minimax_t2a"},lease_seconds=self.lease_seconds)
                    for job in jobs:
                        active.add(asyncio.create_task(self.process(job), name="media-job-" + job["id"]))
                # Refill a freed slot immediately. Keep a periodic scan for new work.
                stop_wait=asyncio.create_task(self.stop_event.wait())
                try:
                    await asyncio.wait(active | {stop_wait},timeout=.5,return_when=asyncio.FIRST_COMPLETED)
                finally:
                    stop_wait.cancel()
                    await asyncio.gather(stop_wait,return_exceptions=True)
        finally:
            for task in active:
                task.cancel()
            if active:
                await asyncio.gather(*active, return_exceptions=True)

    async def process(self, job: dict[str, Any]) -> None:
        job={"provider_result":{},"staged_outputs":[],**job}
        if not isinstance(job.get("generation"),int) or job["generation"]<1:
            raise ValueError("media_job_generation_required")
        lost=asyncio.Event();owner=asyncio.current_task()
        async def heartbeat():
            while True:
                await asyncio.sleep(max(.1,self.lease_seconds/3))
                try:
                    renewed=await self.store.renew_media_job_lease(job["id"],self.owner,
                        job["generation"],self.lease_seconds)
                except Exception as exc:
                    renewed=False
                    event("media.worker.heartbeat_failed",level=40,job_id=job["id"],
                        generation=job["generation"],exc=exc)
                if not renewed:
                    lost.set();owner.cancel();return
        task=asyncio.create_task(heartbeat(),name="media-heartbeat-"+job["id"])
        try:
            with operation('media.worker.claim',new_trace=True,job_id=job['id'],
                    generation=job['generation']):
                add_link(job.get('traceparent',''))
                await self._process_claimed(job)
        except asyncio.CancelledError:
            if not lost.is_set():raise
            event("media.worker.lease_lost",level=30,job_id=job["id"],generation=job["generation"])
        finally:
            task.cancel();await asyncio.gather(task,return_exceptions=True)

    async def _process_claimed(self, job: dict[str, Any]) -> None:
        stage = "claimed";provider_started=None;provider_metric_outcome=""
        try:
            if job.get("phase")=="reconciling_provider" and self.reconciliation_interval==0:
                await self.store.update_media_job(job["id"],self.owner,job["generation"],
                    status="unknown",phase="recovery_required",provider_job_id=job.get("provider_job_id",""),
                    error_code="provider_result_unresolved")
                return
            if job.get("source_job_id") and await self.store.media_cancel_requested(
                    job["id"],self.owner,job["generation"]):
                await self._cancel_external(job);return
            if job["status"] == "cancel_requested" and job["adapter"] in self.external_providers:
                await self._cancel_external(job);return
            if job["status"] == "cancel_requested":
                await self.store.update_media_job(job["id"], self.owner, job["generation"], status="failed", phase="cancel_refused",
                    error_code="media_cancel_not_supported", error_detail="Provider cancellation is not supported")
                return
            if (job["status"] == "running" and job["phase"] == "requesting"
                    and not job.get("provider_job_id")):
                await self.store.update_media_job(job["id"], self.owner, job["generation"], status="unknown", phase="recovery_required",
                    error_code="provider_submission_outcome_unknown",
                    error_detail="Provider request may have been submitted; automatic resubmission is disabled")
                return
            stage = "provider_request" if not job.get("provider_job_id") else "provider_poll"
            if job['status']!='unknown':
                await self.store.update_media_job(job["id"], self.owner, job["generation"], status="running",
                    phase="response_received" if job.get("provider_result") else "provider_polling" if job.get("provider_job_id") else (
                    "preparing_voice_clone" if job.get("references") and job.get("adapter") == "minimax_t2a"
                    else "preparing_references" if job.get("references") else "requesting"))
            provider_started=time.monotonic()
            result=(ProviderResult(**job["provider_result"]) if job.get("provider_result")
                else await self._execute(job))
            original_id = job.get("provider_job_id")
            if original_id and result.provider_job_id and result.provider_job_id != original_id:
                result = _unresolved(original_id)
            provider_phase="poll" if original_id else "submit"
            provider_metric_outcome=result.status
            if job.get("source_job_id") and await self.store.media_cancel_requested(
                    job["id"],self.owner,job["generation"]):
                provider=self.external_providers.get(job["adapter"])
                if (result.status in {"success","failed","cancelled"}
                        and (not provider or not result.provider_job_id)):
                    await self.store.update_media_job(job["id"],self.owner,job["generation"],
                        status="cancelled",phase="terminal",
                        provider_job_id=result.provider_job_id)
                else:
                    await self._cancel_external({**job,"provider_job_id":
                        result.provider_job_id or job.get("provider_job_id","")})
                return
            if result.status == "cancelled":
                await self.store.update_media_job(job["id"],self.owner,job["generation"],
                    status="cancelled",phase="terminal",provider_job_id=result.provider_job_id)
                return
            if result.status == "unknown":
                error_code = result.error_code or ("provider_result_unresolved" if result.provider_job_id
                    else "provider_submission_outcome_unknown")
                await self.store.update_media_job(job["id"], self.owner, job["generation"], status="unknown",
                    phase="recovery_required", provider_job_id=result.provider_job_id,
                    error_code=error_code, error_detail=result.error[:2000],
                    retry_after_seconds=self.reconciliation_interval if result.provider_job_id
                        and error_code=='provider_result_unresolved' else 0)
                return
            if (result.status == "pending" and result.error_code == "provider_rate_limited"
                    and not result.provider_job_id and not original_id and result.retry_after_seconds is None
                    and job["generation"] >= 6):
                await self.store.update_media_job(job["id"], self.owner, job["generation"],
                    status="failed", phase="terminal", error_code="provider_rate_limit_exhausted")
                return
            if result.status == "pending":
                if not result.provider_job_id and not job.get('provider_job_id'):
                    await self.store.record_media_submission_rejection(job['id'],self.owner,job['generation'])
                await self.store.release_media_job_lease(job["id"], self.owner, job["generation"],
                    phase="reconciling_provider" if job['status']=='unknown' else "provider_polling",
                    error_code='provider_result_unresolved' if job['status']=='unknown'
                        else result.error_code or "provider_poll_deferred",
                    error_detail=result.error[:2000],retry_after_seconds=(
                        self.reconciliation_interval if job['status']=='unknown'
                        else result.retry_after_seconds if result.retry_after_seconds is not None else 15))
                return
            if result.status != "success":
                await self.store.update_media_job(job["id"], self.owner, job["generation"], status="failed", phase="terminal",
                    provider_job_id=result.provider_job_id,
                    error_code=result.error_code or "provider_processing_failed",
                    error_detail=result.error[:2000])
                return
            if not job.get("provider_result"):
                await self.store.persist_media_provider_result(job["id"],self.owner,
                    job["generation"],asdict(result))
            specs=(result.outputs or [{"role":"primary","filename":f"{job['kind']}-{job['id'][:8]}",
                "url":result.url,"kind":job["kind"]}])
            completed=list(job.get("staged_outputs") or []);staged_by_role={item["role"]:item for item in completed}
            total_downloaded=sum(value["size"] for value in completed)
            contracts=job.get("output_contracts") or []
            provider=self.external_providers.get(job["adapter"])
            for output in specs:
                if output["role"] in staged_by_role:continue
                stage = "download_" + output["role"]
                downloaded=(await provider.download(job,output,staging_root=self.staging_root,
                    prefix=self.stage_prefix,maximum_bytes=self.settings.max_artifact_bytes) if provider else
                    await self._download(output["url"],expected_kind=output["kind"]))
                try:
                    total_downloaded+=downloaded.size
                    if provider and total_downloaded>128*1024**2:
                        raise ValueError("provider_outputs_too_large")
                    if contracts and not MimeRegistry.matches(downloaded.mime,
                            tuple(contracts[0].get("mime_patterns") or [])):
                        continue
                    if contracts and downloaded.size>contracts[0]["max_item_bytes"]:
                        raise ValueError("provider_selected_output_too_large")
                    if job.get("source_job_id") and await self.store.media_cancel_requested(
                            job["id"],self.owner,job["generation"]):
                        raise MediaCancellationRequested("media_cancellation_requested")
                    stage = "object_store_" + output["role"]
                    object_ref,_=await asyncio.to_thread(self.objects.put_file,downloaded.path,
                        digest=downloaded.sha256,size=downloaded.size)
                    value={"role":output["role"],
                        "filename":self._filename_for_mime(output["filename"],downloaded.mime),
                        "object_ref":object_ref,"mime":downloaded.mime,"size":downloaded.size}
                    completed=await self.store.persist_media_staged_output(job["id"],self.owner,
                        job["generation"],value);staged_by_role[value["role"]]=value
                finally:downloaded.remove()
            stage = "commit"
            if provider and completed and not any(value["role"]=="primary" for value in completed):
                completed=sorted(completed,key=lambda value:value["role"])
                completed=[{**completed[0],"role":"primary"},*completed[1:]]
            if not await self.store.complete_media_job(job["id"], self.owner,
                    provider_job_id=result.provider_job_id, outputs=completed,
                    credits_consumed=result.credits_consumed,generation=job["generation"]):
                raise RuntimeError("stale_media_job_lease")
            total_bytes = sum(output["size"] for output in completed)
            event("media.job.succeeded", job_id=job["id"], provider=job["provider"], model=job["model"],
                bytes=total_bytes)
        except MediaProviderCapacityWait:
            await self.store.release_media_job_lease(job['id'],self.owner,job['generation'],
                phase='provider_capacity_wait',error_code='infrastructure_capacity_wait',
                retry_after_seconds=15)
        except MediaCancellationRequested:
            await self._cancel_external(job)
        except MediaReferencePreparationError as exc:
            detail = str(exc)[:200]
            if exc.rate_limited and not job.get("provider_job_id") and not job.get("provider_started_at"):
                age = (datetime.now(timezone.utc) - job["created_at"]).total_seconds()
                delay = random.randint(15, 30)
                if age + delay <= self.reference_publisher.max_wait_seconds:
                    await self.store.release_media_job_lease(job["id"], self.owner, job["generation"],
                        phase="waiting_reference_asset", error_code="provider_rate_limited",
                        error_detail=detail, retry_after_seconds=delay)
                    event("media.reference.retry_scheduled", job_id=job["id"], error_code="provider_rate_limited")
                    return
            error_code = ("media_reference_rate_limited" if exc.rate_limited and not job.get("provider_job_id") and not job.get("provider_started_at") else "media_reference_policy_rejected"
                if "SensitiveContentDetected" in detail or "PolicyViolation" in detail
                else "media_reference_unavailable")
            await self.store.update_media_job(job["id"], self.owner, job["generation"], status="failed", phase="terminal",
                error_code=error_code, error_detail=detail)
            event("media.reference.failed", level=30, job_id=job["id"], error_code=error_code)
        except httpx.HTTPError as exc:
            if stage.startswith("download"):
                await self.store.release_media_job_lease(job["id"], self.owner, job["generation"],
                    phase="provider_output_retry", error_code="provider_output_unavailable",
                    error_detail=f"{stage}:{type(exc).__name__}", retry_after_seconds=15)
                event("media.output.retry_scheduled", level=30, job_id=job["id"], provider=job["provider"],
                    model=job["model"], failure_stage=stage, exc=exc)
            elif (stage == "provider_poll" and job.get("adapter") == "minimax_t2a"
                    and job.get("provider_job_id")):
                started = job.get("provider_started_at")
                if isinstance(started, str):
                    started = datetime.fromisoformat(started)
                if isinstance(started, datetime) and started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                elapsed = ((datetime.now(timezone.utc) - started).total_seconds()
                    if isinstance(started, datetime) else 0)
                if elapsed >= self.settings.audio_task_timeout_seconds:
                    await self.store.update_media_job(job["id"], self.owner, job["generation"], status="unknown",
                        phase="recovery_required", provider_job_id=job["provider_job_id"],
                        error_code="provider_result_unresolved",
                        error_detail=f"provider_poll:{type(exc).__name__}:after_reconciliation_window")
                else:
                    await self.store.release_media_job_lease(job["id"], self.owner, job["generation"],
                        phase="provider_polling", error_code="provider_poll_unavailable",
                        error_detail=f"provider_poll:{type(exc).__name__}", retry_after_seconds=15)
                event("media.audio.poll_transport_failure", level=30, job_id=job["id"],
                    provider=job["provider"], model=job["model"], elapsed_seconds=round(elapsed),
                    exc=exc)
            else:
                handle = job.get("provider_job_id") or ""
                code = _unresolved(handle).error_code if stage in {"provider_request","provider_poll"} else "worker_error"
                await self.store.update_media_job(job["id"], self.owner, job["generation"], status="unknown",
                    phase="recovery_required", error_code=code, provider_job_id=handle,
                    retry_after_seconds=self.reconciliation_interval if handle else 0,
                    error_detail=f"{stage}:{type(exc).__name__}")
                event("media.job.unknown", level=40, job_id=job["id"], provider=job["provider"],
                    model=job["model"], failure_stage=stage, exc=exc)
        except ValueError as exc:
            rejected=stage.startswith("download_") and str(exc)=="invalid_provider_result_url"
            code="provider_output_url_rejected" if rejected else "provider_result_invalid"
            await self.store.update_media_job(job["id"], self.owner, job["generation"], status="failed", phase="terminal",
                error_code=code, error_detail=f"{stage}:{type(exc).__name__}")
            event("media.job.invalid_result", level=40, job_id=job["id"], provider=job["provider"],
                model=job["model"], failure_stage=stage, error_code=code)
        except Exception as exc:
            if stage.startswith(("download_","object_store_")):
                await self.store.release_media_job_lease(job["id"],self.owner,job["generation"],
                    phase="provider_output_retry",error_code="provider_output_unavailable",
                    error_detail=f"{stage}:{type(exc).__name__}",retry_after_seconds=15)
                event("media.output.retry_scheduled",level=40,job_id=job["id"],provider=job["provider"],
                    model=job["model"],failure_stage=stage,exc=exc)
            else:
                await self.store.update_media_job(job["id"], self.owner, job["generation"], status="unknown", phase="recovery_required",
                    error_code="worker_error", error_detail=f"{stage}:{type(exc).__name__}")
                event("media.job.unknown", level=40, job_id=job["id"], provider=job["provider"], model=job["model"],
                    failure_stage=stage, exc=exc)
        finally:
            if provider_started is not None:
                provider_phase="poll" if job.get("provider_job_id") else "submit"
                outcome=provider_metric_outcome or "failed"
                business_metric('updream.provider.operation.count',1,provider=job["provider"],
                    phase=provider_phase,outcome=outcome)
                business_metric('updream.provider.operation.duration',
                    (time.monotonic()-provider_started)*1000,provider=job["provider"],
                    phase=provider_phase,outcome=outcome)

    async def _cancel_external(self,job:dict)->None:
        provider=self.external_providers.get(job["adapter"])
        if not provider:raise RuntimeError("media_cancel_adapter_unavailable")
        if job.get("provider_job_id"):
            result=await provider.cancel(job)
        elif job["phase"]=="requesting" or job.get("provider_started_at"):
            result=ProviderResult("unknown",error_code="provider_submission_outcome_unknown")
        else:result=ProviderResult("cancelled")
        if result.status=="pending":
            await self.store.release_media_job_lease(job["id"],self.owner,job["generation"],
                phase="cancelling",error_code=result.error_code,retry_after_seconds=5)
        else:
            await self.store.update_media_job(job["id"],self.owner,job["generation"],
                status=result.status,phase="terminal" if result.status=="cancelled" else "recovery_required",
                provider_job_id=result.provider_job_id,error_code=result.error_code)

    async def _execute(self, job: dict[str, Any]) -> ProviderResult:
        provider=self.external_providers.get(job["adapter"])
        if provider:
            if not job.get("provider_job_id"):
                prepared=await provider.prepare(job)
                if prepared:return prepared
                if await self.store.media_cancel_requested(job["id"],self.owner,
                        job["generation"],begin_submission=True):
                    raise MediaCancellationRequested("media_cancellation_requested")
                job["phase"]="requesting"
                job["provider_started_at"]=datetime.now(timezone.utc)
                accepted=await provider.submit(job)
                if accepted.status!="accepted":
                    if accepted.status!="unknown":
                        await self.store.record_media_submission_rejection(job["id"],
                            self.owner,job["generation"])
                        job["phase"]="prepared";job["provider_started_at"]=None
                    return accepted
                job["provider_job_id"]=accepted.provider_job_id
                await self.store.update_media_job(job["id"],self.owner,job["generation"],
                    status="running",phase="provider_polling",provider_job_id=accepted.provider_job_id)
                job["phase"]="provider_polling"
            return await provider.poll(job)
        if not job.get("provider_job_id") and job.get("references") and job["adapter"] not in {"tripo_v3", "minimax_t2a"}:
            job = {**job, "references": await self.reference_publisher.prepare(job,
                require_ark=job["adapter"] == "ark_video_v2")}
        if not job.get('provider_job_id'):
            if await self.store.media_cancel_requested(job['id'],self.owner,job['generation'],
                    begin_submission=True):
                raise MediaCancellationRequested('media_cancellation_requested')
            job['phase']='requesting'
            job['provider_started_at']=datetime.now(timezone.utc)
        if job["adapter"] == "ark_image":
            return await self._ark_image(job)
        if job["adapter"] == "ark_video_v2":
            return await self._ark_video(job)
        if job["adapter"] == "happywan_video":
            return await self._happywan_video(job)
        if job["adapter"] == "minimax_t2a":
            return await self._minimax_audio(job)
        if job["adapter"] == "tripo_v3":
            return await self._tripo(job)
        return ProviderResult("failed", error="media_adapter_not_configured")

    async def _client(self):
        return observed_async_client('media-provider',timeout=httpx.Timeout(60, connect=10), follow_redirects=False, trust_env=False)

    async def _image_client(self):
        if "_client" in self.__dict__:
            return await self._client()
        timeout=getattr(self.settings,"image_task_timeout_seconds",300)
        return observed_async_client('media-provider',timeout=httpx.Timeout(timeout,connect=10),
            follow_redirects=False,trust_env=False)

    async def _reference_url(self, reference: dict[str, Any]) -> str:
        value = reference.get("asset_uri") or reference.get("public_url") or ""
        if not value:
            raise MediaReferencePreparationError("media_reference_not_published")
        if value.startswith("asset://"):
            if not re.fullmatch(r"asset://asset-[A-Za-z0-9-]{4,160}", value):
                raise MediaReferencePreparationError("invalid_ark_asset_uri")
            return value
        parsed = urlsplit(value)
        public=urlsplit(str(self.settings.object_public_endpoint).rstrip("/"))
        media_prefix=str(self.settings.media_reference_prefix).strip("/")
        kind=str(reference.get("kind") or "image")
        prefix=(public.path.rstrip("/")+"/"+quote(str(self.settings.object_bucket),safe="")+
            "/"+quote(media_prefix,safe="/")+"/"+quote(kind,safe="")+"/")
        if (public.scheme!="https" or public.query or public.fragment
                or parsed.scheme != public.scheme or parsed.netloc != public.netloc
                or not parsed.path.startswith(prefix) or parsed.query or parsed.fragment):
            raise MediaReferencePreparationError("unstable_or_internal_media_reference_url")
        return value

    @staticmethod
    def _ordered_references(job: dict[str, Any]) -> list[dict[str, Any]]:
        source = {"edit_video": "edit_source", "extend_video": "extend_source"}.get(
            job.get("generation_mode", ""))
        values = list(job.get("references") or [])
        ordered = sorted(enumerate(values),
            key=lambda item: (0 if source and item[1].get("usage") == source else 1, item[0]))
        return [item[1] for item in ordered]

    @staticmethod
    def _video_prompt(mode: str, parameters: dict[str, Any]) -> str:
        prompt = parameters.get("prompt", "")
        if mode == "edit_video":
            return "严格编辑视频1，未提及的内容保持不变。" + prompt
        if mode == "extend_video":
            direction = {"forward":"向前","backward":"向后","both":"同时向前和向后"}.get(
                parameters.get("extend_direction"),"向前")
            return f"{direction}延长视频1。" + prompt
        return prompt

    async def _ark_image(self, job: dict[str, Any]) -> ProviderResult:
        base = self.settings.upstream_image.rstrip("/")
        key = os.environ.get("SANDBOX_HARNESS_UPSTREAM_IMAGE_KEY", "")
        p = self.catalog.provider_parameters("image",job["model"],job["parameters"],
            generation_mode=job.get("generation_mode") or "text_to_image")
        model = {"seedream-5.0": os.environ.get("SANDBOX_HARNESS_ARK_IMAGE_MODEL_SEEDREAM_5_0",
            "doubao-seedream-5-0-pro-260628")}.get(job["model"], job["model"])
        payload = {"model": model, "prompt": p.get("prompt", ""), "response_format": "url",
                   "size": p.get("size", "2048x2048"), "watermark": False}
        references = self._ordered_references(job)
        if references:
            urls = [await self._reference_url(item) for item in references]
            payload["image"] = urls[0] if len(urls) == 1 else urls
        if not await self.store.update_media_job(job["id"], self.owner, job["generation"], status="running", phase="requesting"):
            return ProviderResult("failed", error="media_job_lease_lost")
        async with await self._image_client() as client:
            response = await client.post(urljoin(base + "/", "images/generations"),
                headers={"Authorization": "Bearer " + key}, json=payload)
        raw = _receipt(response)
        items = raw.get("data")
        rows = [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []
        url = next((_url(x["url"]) for x in rows if x.get("url")), "")
        has_error = raw.get("error") or raw.get("code") not in (None, 0, "0") or any(
            item.get("error") for item in rows)
        if (response.status_code >= 500 or (url and (has_error or not response.is_success))
                or (response.is_success and not url and not has_error)):
            return _unresolved()
        provider_error = raw.get("error") or next((row["error"] for row in rows if row.get("error")), {})
        if not isinstance(provider_error, dict):
            provider_error = {}
        provider_code = provider_error.get("code") or raw.get("code")
        provider_reason = provider_error.get("message") or raw.get("message")
        error = "" if url else external_error_detail(provider_code or f"HTTP{response.status_code}",
            provider_reason or ("Provider returned no image result" if response.is_success
                else "Provider rejected the image request"))
        error_code = classify_provider_error(response.status_code, provider_code,
            "provider_result_invalid" if response.is_success else "provider_submission_rejected",numeric_codes=False)
        status = ("success" if response.is_success and url else "pending"
            if error_code == "provider_rate_limited" else "unknown"
            if error_code == "provider_service_unavailable" else "failed")
        return ProviderResult(status, url=url, error=error,
            error_code="" if status == "success" else (
                "provider_submission_outcome_unknown" if status == "unknown" else error_code))

    async def _ark_video(self, job: dict[str, Any]) -> ProviderResult:
        base = self.settings.upstream_video.rstrip("/")
        key = os.environ.get("SANDBOX_HARNESS_UPSTREAM_VIDEO_KEY", "")
        p = job["parameters"]
        model = {"sed2": os.environ.get("SANDBOX_HARNESS_ARK_VIDEO_MODEL_SED2", "seedance-2.0")}.get(job["model"], job["model"])
        task_id = str(job.get("provider_job_id") or "")
        if task_id:
            event("media.provider.resumed", job_id=job["id"], provider="ark", provider_job_id=task_id)
        if not task_id:
            mode = job.get("generation_mode") or "text_to_video"
            content = [{"type": "text", "text": self._video_prompt(mode, p)}]
            for reference in self._ordered_references(job):
                url = await self._reference_url(reference)
                role = reference["role"]
                if role in {"reference_image", "first_frame", "last_frame"}:
                    content.append({"type": "image_url", "image_url": {"url": url}, "role": role})
                elif role == "reference_video":
                    content.append({"type": "video_url", "video_url": {"url": url}, "role": role})
                else:
                    content.append({"type": "audio_url", "audio_url": {"url": url}, "role": role})
            duration = -1 if mode == "edit_video" else p.get("duration", 5)
            ratio = "adaptive" if mode in {"edit_video", "extend_video"} else p.get("aspect_ratio", "16:9")
            payload = {"model": model, "content": content,
                       "duration": duration, "ratio": ratio,
                       "resolution": p.get("resolution", "480p"), "generate_audio": bool(p.get("generate_audio", False))}
            if not await self.store.update_media_job(job["id"], self.owner, job["generation"], status="running", phase="requesting"):
                return ProviderResult("failed", error="media_job_lease_lost")
            async with await self._client() as client:
                response = await client.post(urljoin(base + "/", "contents/generations/tasks"),
                    headers={"Authorization": "Bearer " + key}, json=payload)
            raw = _receipt(response)
            task_id = _handle(raw.get("id") or raw.get("task_id"))
            if task_id and _mismatched(raw, task_id, "id", "task_id"):
                return _unresolved()
            if task_id and (not response.is_success or raw.get("error") or raw.get("code") not in (None,0,"0")):
                return _unresolved(task_id)
            if (response.status_code >= 500 or (not task_id and
                    ("id" in raw or "task_id" in raw or (response.is_success and not raw.get("error") and not raw.get("code"))))):
                return _unresolved()
            if not task_id:
                provider_error = raw.get("error") if isinstance(raw.get("error"), dict) else {}
                provider_code = provider_error.get("code") or raw.get("code")
                error_code = classify_provider_error(response.status_code,provider_code,"provider_submission_rejected",numeric_codes=False)
                status = ("pending" if error_code == "provider_rate_limited" else "unknown"
                    if error_code == "provider_service_unavailable" else "failed")
                return ProviderResult(status, error=provider_error_detail(provider_code,
                    provider_error.get("message") or raw.get("message")),error_code=(
                    "provider_submission_outcome_unknown" if status == "unknown" else error_code))
            if not await self.store.update_media_job(job["id"], self.owner, job["generation"], status="running",
                    phase="provider_polling", provider_job_id=task_id):
                return ProviderResult("failed", provider_job_id=task_id, error="media_job_lease_lost")
            job["provider_job_id"] = task_id
            event("media.provider.submitted", job_id=job["id"], provider="ark", provider_job_id=task_id)
        async for last in _poll_window(job, 5, self.settings.video_task_timeout_seconds):
            async with await self._client() as client:
                poll = await client.get(urljoin(base + "/", f"contents/generations/tasks/{task_id}"),
                    headers={"Authorization": "Bearer " + key})
            body = _receipt(poll)
            if _mismatched(body, task_id, "id", "task_id") or (poll.is_success and not body):
                return _unresolved(task_id)
            if not poll.is_success:
                if last:
                    return _unresolved(task_id)
                provider_error = body.get("error") if isinstance(body.get("error"), dict) else {}
                provider_code = provider_error.get("code") or body.get("code")
                error_code = classify_provider_error(poll.status_code, provider_code,
                    "provider_service_unavailable",numeric_codes=False)
                return ProviderResult("pending" if error_code in {
                    "provider_rate_limited", "provider_service_unavailable"} else "failed",
                    provider_job_id=task_id, error=f"video_poll_http_{poll.status_code}",
                    error_code=error_code)
            status = str(body.get("status", "")).lower()
            if status in {"succeeded", "success", "completed"}:
                if body.get("error") or body.get("code") not in (None,0,"0"):
                    return _unresolved(task_id)
                content = body.get("content")
                url = _url(content.get("video_url") if isinstance(content, dict) else None) or _url(body.get("video_url"))
                return ProviderResult("success" if url else "failed", url=url, provider_job_id=task_id,
                    error="video_result_missing" if not url else "",
                    error_code="provider_result_invalid" if not url else "")
            if status in {"failed", "cancelled", "canceled"}:
                provider_error = body.get("error") if isinstance(body.get("error"), dict) else {}
                provider_code = provider_error.get("code") or body.get("code")
                return ProviderResult("failed", provider_job_id=task_id, error=provider_error_detail(
                    provider_code,provider_error.get("message") or body.get("message")),
                    error_code=classify_provider_error(poll.status_code,provider_code,numeric_codes=False))
            if status == "expired":
                return ProviderResult("failed", provider_job_id=task_id, error="video_provider_expired",
                    error_code="provider_job_expired")
            progress = body.get("progress")
            await self.store.update_media_job(job["id"], self.owner, job["generation"], status="running", phase="provider_polling",
                provider_job_id=task_id, progress=progress if isinstance(progress, int) else None)
        return ProviderResult("unknown", provider_job_id=task_id, error="video_timeout",
            error_code="provider_result_unresolved")

    async def _happywan_video(self, job: dict[str, Any]) -> ProviderResult:
        provider,model_id="happywan","happywan"
        key = os.environ.get("SANDBOX_HARNESS_UPSTREAM_VIDEO_KEY", "")
        task_url = self.settings.dashscope_video_task_url.rstrip("/")
        task_id = str(job.get("provider_job_id") or "")
        if task_id:
            event("media.provider.resumed", job_id=job["id"], provider=provider,
                provider_job_id=task_id)
        if not task_id:
            create_url = self.settings.dashscope_video_create_url
            references = self._ordered_references(job)
            mode=job.get("generation_mode") or "edit_video"
            media=[{"type":reference["role"],"url":await self._reference_url(reference)}
                for reference in references]
            task_type={"multimodal_reference":"reference","edit_video":"edit",
                "extend_video":"extend"}.get(mode,"auto")
            parameters={"reference_task_type":task_type,
                "resolution":str(job["parameters"].get("resolution","1080p")).upper(),
                "ratio":job["parameters"].get("aspect_ratio","adaptive"),
                "duration":job["parameters"].get("duration",-1),
                "audio":bool(job["parameters"].get("generate_audio",True)),
                "output_format":job["parameters"].get("output_format","mp4"),
                "watermark":bool(job["parameters"].get("watermark",False))}
            payload={"model":model_id,"input":{"prompt":self._video_prompt(mode,job["parameters"]),
                **({"media":media} if media else {})},"parameters":parameters}
            headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json",
                "X-DashScope-Async": "enable"}
            if not await self.store.update_media_job(job["id"], self.owner, job["generation"],
                    status="running", phase="requesting"):
                return ProviderResult("failed", error="media_job_lease_lost")
            try:
                async with await self._client() as client:
                    response = await client.post(create_url, headers=headers, json=payload)
            except httpx.HTTPError:
                return ProviderResult("unknown", error="dashscope_video_submit_transport_unknown",
                    error_code="provider_submission_outcome_unknown")
            try:
                body = response.json()
            except (ValueError, TypeError):
                body = None
            output = body.get("output", {}) if isinstance(body, dict) else {}
            if not isinstance(output, dict):
                return _unresolved()
            task_id = _handle(output.get("task_id"))
            if not task_id and ("task_id" in output or response.status_code >= 500):
                return _unresolved()
            provider_code = output.get("code") or (body.get("code") if isinstance(body, dict) else None)
            if not task_id:
                error_code = classify_provider_error(response.status_code, provider_code,
                    "provider_result_invalid" if response.is_success else "provider_submission_rejected",numeric_codes=False)
                status = ("pending" if error_code == "provider_rate_limited" else "unknown"
                    if response.status_code >= 500 or response.is_success else "failed")
                return ProviderResult(status, error=provider_error_detail(
                    provider_code,output.get("message") or (body.get("message") if isinstance(body,dict) else "")),
                    error_code="provider_submission_outcome_unknown" if status == "unknown" else error_code)
            if not await self.store.update_media_job(job["id"], self.owner, job["generation"], status="running",
                    phase="provider_polling", provider_job_id=task_id):
                return ProviderResult("failed", provider_job_id=task_id, error="media_job_lease_lost")
            event("media.provider.submitted", job_id=job["id"], provider=provider,
                provider_job_id=task_id)
        started = job.get("provider_started_at")
        if isinstance(started, str):
            started = datetime.fromisoformat(started)
        if isinstance(started, datetime) and started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        elapsed = ((datetime.now(timezone.utc) - started).total_seconds()
            if isinstance(started, datetime) else 0)

        def deferred(error: str, error_code: str) -> ProviderResult:
            if elapsed >= self.settings.video_task_timeout_seconds:
                return ProviderResult("unknown", provider_job_id=task_id,
                    error=error + "_after_reconciliation_window",
                    error_code="provider_result_unresolved")
            return ProviderResult("pending", provider_job_id=task_id,
                error=error, error_code=error_code)

        await asyncio.sleep(5)
        try:
            async with await self._client() as client:
                response = await client.get(f"{task_url}/{task_id}",
                    headers={"Authorization": "Bearer " + key})
        except httpx.HTTPError:
            return deferred("dashscope_video_poll_unavailable", "provider_poll_unavailable")
        try:
            body = response.json()
        except (ValueError, TypeError):
            return deferred("dashscope_video_poll_invalid_response", "provider_poll_unavailable")
        output = body.get("output", {}) if isinstance(body, dict) else {}
        if not isinstance(output, dict) or _mismatched(output, task_id, "task_id"):
            return _unresolved(task_id)
        provider_code = output.get("code") or (body.get("code") if isinstance(body, dict) else None)
        if not response.is_success:
            error_code = classify_provider_error(response.status_code, provider_code,
                "provider_service_unavailable",numeric_codes=False)
            if error_code in {"provider_rate_limited", "provider_service_unavailable"}:
                return deferred(f"dashscope_video_poll_http_{response.status_code}", error_code)
            return ProviderResult("failed", provider_job_id=task_id,
                error=f"dashscope_video_poll_http_{response.status_code}", error_code=error_code)
        status = str(output.get("task_status") or "").upper()
        if status == "SUCCEEDED":
            if provider_code not in (None, "", 0, "0"):
                return _unresolved(task_id)
            url = _url(output.get("video_url"))
            return ProviderResult("success" if url else "failed", url=url,
                provider_job_id=task_id, error="dashscope_video_result_missing" if not url else "",
                error_code="provider_result_invalid" if not url else "")
        if status in {"FAILED", "CANCELED", "CANCELLED"}:
            return ProviderResult("failed", provider_job_id=task_id,
                error=provider_error_detail(provider_code,output.get("message")),
                error_code=classify_provider_error(response.status_code,provider_code,numeric_codes=False))
        if status == "UNKNOWN":
            return ProviderResult("unknown", provider_job_id=task_id,
                error="dashscope_video_provider_status_unknown", error_code="provider_result_unresolved")
        if elapsed >= self.settings.video_task_timeout_seconds:
            return ProviderResult("unknown", provider_job_id=task_id,
                error="dashscope_video_processing_timeout", error_code="provider_result_unresolved")
        return ProviderResult("pending", provider_job_id=task_id,
            error="dashscope_video_processing", error_code="provider_poll_deferred")

    async def _minimax_audio(self, job: dict[str, Any]) -> ProviderResult:
        base = self.settings.upstream_audio.rstrip("/")
        key = os.environ.get("SANDBOX_HARNESS_UPSTREAM_AUDIO_KEY", "")
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        task_id = str(job.get("provider_job_id") or "")
        provider_started_at = job.get("provider_started_at")
        if isinstance(provider_started_at, str):
            provider_started_at = datetime.fromisoformat(provider_started_at)
        if isinstance(provider_started_at, datetime) and provider_started_at.tzinfo is None:
            provider_started_at = provider_started_at.replace(tzinfo=timezone.utc)
        if task_id:
            event("media.provider.resumed", job_id=job["id"], provider="minimax", provider_job_id=task_id)
        if not task_id:
            p = job["parameters"]
            voice_id = p.get("voice_id", "male-qn-qingse")
            if job.get("references"):
                try:
                    voice_id = await self.voice_clones.prepare(job)
                except MiniMaxVoiceClonePending as exc:
                    return ProviderResult("pending", error=str(exc), error_code="provider_rate_limited"
                        if "rate" in str(exc) else "provider_poll_deferred")
                except MiniMaxVoiceCloneError as exc:
                    code = (str(exc) if str(exc) in {"voice_clone_input_invalid",
                        "voice_clone_permission_denied", "provider_content_policy_rejected",
                        "provider_authentication_failed", "provider_permission_denied"}
                        else "voice_clone_failed")
                    return ProviderResult("failed", error=exc.detail or str(exc), error_code=code)
            payload = {"model": job["model"], "text": p.get("text", ""),
                       "voice_setting": {"voice_id": voice_id, "speed": p.get("speed", 1), "vol": 1, "pitch": 0},
                       "audio_setting": {"format": p.get("audio_format", "mp3"), "audio_sample_rate": 32000, "bitrate": 128000, "channel": 2}}
            if not await self.store.update_media_job(job['id'],self.owner,job['generation'],
                    status='running',phase='requesting'):
                return ProviderResult('failed',error='media_job_lease_lost')
            async with await self._client() as client:
                response = await client.post(urljoin(base + "/", "t2a_async_v2"), headers=headers, json=payload)
            raw = _receipt(response)
            task_id = _handle(raw.get("task_id"))
            base_resp = raw.get("base_resp", {})
            if not isinstance(base_resp, dict):
                return _unresolved(task_id)
            code = base_resp.get("status_code")
            if not task_id and type(code) is int and code in {1000, 1001, 1013}:
                return ProviderResult("unknown", error=f"audio_submission_outcome_unknown:{code}",
                    error_code="provider_submission_outcome_unknown")
            if (response.status_code >= 500 or (task_id and (not response.is_success or code not in (0, None)))
                    or (not task_id and ("task_id" in raw or (response.is_success and not code)))):
                return _unresolved(task_id)
            if not task_id:
                if response.status_code == 429 or code == 1002:
                    return ProviderResult("pending", error="audio_submit_rate_limited",
                        error_code="provider_rate_limited")
                if job.get("references"):
                    exists = await self.voice_clones.voice_exists(voice_id)
                    if exists is False:
                        await self.voice_clones.invalidate(job, voice_id)
                        return ProviderResult("pending", error="voice_clone_revalidation_required")
                    if exists is None:
                        return ProviderResult("pending", error="voice_clone_lookup_unavailable")
                return ProviderResult("failed", error=f"audio_submit_failed:{code}",
                    error_code=classify_provider_error(response.status_code,code,"provider_submission_rejected"))
            if not await self.store.update_media_job(job["id"], self.owner, job["generation"], status="running",
                    phase="provider_polling", provider_job_id=task_id):
                return ProviderResult("failed", provider_job_id=task_id, error="media_job_lease_lost")
            job["provider_job_id"] = task_id
            provider_started_at = datetime.now(timezone.utc)
            if job.get("references"):
                await self.voice_clones.touch(job, voice_id)
            event("media.provider.submitted", job_id=job["id"], provider="minimax", provider_job_id=task_id)
        await asyncio.sleep(5)
        async with await self._client() as client:
            poll = await client.get(urljoin(base + "/", "query/t2a_async_query_v2"),
                headers=headers, params={"task_id": task_id})
        elapsed = ((datetime.now(timezone.utc) - provider_started_at).total_seconds()
            if isinstance(provider_started_at, datetime) else 0)
        if not poll.is_success:
            if elapsed >= self.settings.audio_task_timeout_seconds:
                return ProviderResult("unknown", provider_job_id=task_id,
                    error=f"audio_poll_http_{poll.status_code}_after_reconciliation_window",
                    error_code="provider_result_unresolved")
            error_code = classify_provider_error(poll.status_code, None,
                "provider_service_unavailable")
            return ProviderResult("pending" if error_code in {
                "provider_rate_limited", "provider_service_unavailable"} else "failed",
                provider_job_id=task_id, error=f"audio_poll_http_{poll.status_code}",
                error_code=error_code)
        body = _receipt(poll)
        if not body or _mismatched(body, task_id, "task_id"):
            return _unresolved(task_id)
        status = str(body.get("status", "")).lower()
        base_resp = body.get("base_resp", {})
        if not isinstance(base_resp, dict):
            return _unresolved(task_id)
        if status == "success":
            if base_resp.get("status_code") not in (None, 0):
                return _unresolved(task_id)
            file_id = _handle(body.get("file_id"))
            if not file_id:
                return _unresolved(task_id)
            async with await self._client() as client:
                file_resp = await client.get(urljoin(base + "/", "files/retrieve"),
                    headers=headers, params={"file_id": file_id})
            if not file_resp.is_success:
                output_error = classify_provider_error(file_resp.status_code, None,
                    "provider_output_unavailable")
                if output_error in {"provider_authentication_failed", "provider_permission_denied",
                        "provider_input_invalid", "provider_content_policy_rejected"}:
                    return ProviderResult("failed", provider_job_id=task_id,
                        error=f"audio_file_http_{file_resp.status_code}", error_code=output_error)
                return ProviderResult("pending", provider_job_id=task_id,
                    error=f"audio_file_http_{file_resp.status_code}",
                    error_code="provider_output_unavailable")
            else:
                file = _receipt(file_resp).get("file")
                if not isinstance(file, dict) or _mismatched(file, file_id, "file_id"):
                    return _unresolved(task_id)
                url = _url(file.get("download_url"))
                if url:
                    return ProviderResult("success", url=url, provider_job_id=task_id)
                status = "file_url_unreported"
        if status in {"failed", "expired"}:
            code = body.get("base_resp", {}).get("status_code") or body.get("code")
            return ProviderResult("failed", provider_job_id=task_id,
                error="audio_provider_" + status,
                error_code="provider_job_expired" if status == "expired" else classify_provider_error(
                    poll.status_code, code))
        if elapsed >= self.settings.audio_task_timeout_seconds:
            return ProviderResult("unknown", provider_job_id=task_id,
                error="audio_processing_outlived_reconciliation_window",
                error_code="provider_result_unresolved")
        event("media.audio.poll_deferred", job_id=job["id"], provider="minimax",
            provider_job_id=task_id, elapsed_seconds=round(elapsed), provider_status=status or "unreported")
        return ProviderResult("pending", provider_job_id=task_id, error="audio_still_processing",
            error_code="provider_poll_deferred")

    @staticmethod
    def _filename_for_mime(filename: str, mime: str) -> str:
        extension = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp",
            "video/mp4":"mp4","video/quicktime":"mov",
            "model/gltf-binary": "glb", "application/vnd.autodesk.fbx": "fbx",
            "model/obj": "obj", "model/stl": "stl", "model/vnd.usdz+zip": "usdz",
            "model/3mf": "3mf", "model/gltf+zip": "zip", "model/gltf+json": "gltf",
            "model/obj+zip": "zip"}.get(mime)
        if not extension:
            return filename
        stem = filename.rsplit(".", 1)[0] if "." in filename else filename
        return f"{stem}.{extension}"

    @staticmethod
    def _validated_tripo_output_url(value: str) -> str:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme != "https" or not host or parsed.username or parsed.password
                or host == "localhost" or host.endswith((".local", ".internal", ".bilibili.co"))):
            raise ValueError("tripo_result_url_not_public")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise ValueError("tripo_result_url_not_public")
        return value

    @staticmethod
    def _tripo_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
        allowed = {"prompt", "negative_prompt", "face_limit", "texture", "pbr",
            "texture_quality", "geometry_quality", "auto_size", "quad", "smart_low_poly",
            "model_seed", "image_seed", "texture_seed", "enable_image_autofix", "texture_alignment",
            "orientation", "smart_uv", "bake", "export_orientation", "export_uv"}
        result = {key: value for key, value in parameters.items() if key in allowed}
        if result.get("texture") is False:
            result["pbr"] = False
        return result

    @staticmethod
    def _tripo_retry_delay(response: Any, attempt: int) -> float:
        headers = getattr(response, "headers", {}) or {}
        retry_after = headers.get("Retry-After") or headers.get("retry-after")
        if retry_after:
            try:
                return min(32.0, max(1.0, float(retry_after)))
            except ValueError:
                pass
        reset = headers.get("X-RateLimit-Reset") or headers.get("x-ratelimit-reset")
        if reset:
            try:
                return min(32.0, max(1.0, float(reset) - time.time()))
            except ValueError:
                pass
        return min(32.0, float(2 ** attempt))

    async def _tripo_payload(self, job: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        mode = job.get("generation_mode") or "text_to_model"
        parameters = job["parameters"]
        payload = self._tripo_parameters(parameters)
        if mode in {"text_to_model", "image_to_model", "multiview_to_model"}:
            payload["model"] = job["model"]
        endpoints = {
            "text_to_model": "generation/text-to-model",
            "image_to_model": "generation/image-to-model",
            "multiview_to_model": "generation/multiview-to-model",
            "texture_model": "models/texture",
            "decimate_model": "mesh/decimate",
            "convert_model": "models/convert",
        }
        if mode not in endpoints:
            raise ValueError("tripo_generation_mode_invalid")
        references = job.get("references") or []
        if mode in {"image_to_model", "multiview_to_model"}:
            prepared = await self.reference_publisher.prepare(job, require_ark=False)
            values = []
            role_to_view = {"front_view": "front", "left_view": "left",
                "back_view": "back", "right_view": "right"}
            for reference in prepared:
                url = await self._reference_url(reference)
                if mode == "image_to_model":
                    payload["input"] = url
                else:
                    values.append({role_to_view[reference["role"]]: url})
            if mode == "multiview_to_model":
                payload["inputs"] = values
        elif mode in {"texture_model", "decimate_model", "convert_model"}:
            payload["input"] = await self.store.resolve_tripo_input_job(job["id"], parameters["input_job_id"])
            if mode == "texture_model":
                payload["model"] = "v3.0-20250812"
                if parameters.get("texture_prompt"):
                    payload["texture_prompt"] = {"text": parameters["texture_prompt"]}
            elif mode == "decimate_model":
                payload["model"] = parameters.get("topology_model", "v3.0")
            else:
                payload["format"] = parameters["target_format"]
        return endpoints[mode], payload

    async def _tripo(self, job: dict[str, Any]) -> ProviderResult:
        base = self.settings.tripo_base_url.rstrip("/") + "/"
        headers = {"Authorization": "Bearer " + self.settings.tripo_api_key,
            "Content-Type": "application/json"}
        task_id = str(job.get("provider_job_id") or "")
        if task_id:
            event("media.provider.resumed", job_id=job["id"], provider="tripo",
                provider_job_id=task_id)
        if not task_id:
            endpoint, payload = await self._tripo_payload(job)
            if not await self.store.update_media_job(job["id"], self.owner, job["generation"], status="running",
                    phase="requesting"):
                return ProviderResult("failed", error="media_job_lease_lost")
            maximum_retries = int(getattr(self.settings, "tripo_submit_max_retries", 5))
            attempt = max(0,job["generation"]-1)
            try:
                async with await self._client() as client:
                    response = await client.post(urljoin(base, endpoint), headers=headers, json=payload)
            except (httpx.TimeoutException, httpx.TransportError):
                return ProviderResult("unknown", error="tripo_submit_transport_error")
            if response.status_code == 429:
                data = _receipt(response).get("data")
                if isinstance(data, dict) and "task_id" in data:
                    return _unresolved(_handle(data["task_id"]))
                if attempt >= maximum_retries:
                    return ProviderResult("failed", error="tripo_submit_rate_limited",
                        error_code="provider_rate_limit_exhausted")
                delay = self._tripo_retry_delay(response, attempt)
                event("media.provider.rate_limited", level=30, job_id=job["id"], provider="tripo",
                    retry_seconds=delay, retry_attempt=attempt + 1)
                return ProviderResult("pending",error_code="provider_rate_limited",
                    retry_after_seconds=delay)
            try:
                raw = response.json()
            except ValueError:
                uncertain = response.is_success or response.status_code >= 500
                return ProviderResult("unknown" if uncertain else "failed",
                    error="tripo_submit_invalid_response",error_code="provider_submission_outcome_unknown"
                    if uncertain else classify_provider_error(response.status_code,None,"provider_submission_rejected"))
            data = raw.get("data") if isinstance(raw, dict) else None
            task_id = _handle(data.get("task_id")) if isinstance(data, dict) else ""
            if task_id and (not response.is_success or raw.get("code") not in (None, 0, "0")):
                return _unresolved(task_id)
            if not task_id:
                code = raw.get("code") if isinstance(raw, dict) else None
                suffix = re.sub(r"[^A-Za-z0-9_.-]", "_", str(code))[:80] if code is not None else "missing"
                uncertain = response.is_success or response.status_code >= 500
                return ProviderResult("unknown" if uncertain else "failed",
                    error="tripo_submit_failed:" + suffix,error_code="provider_submission_outcome_unknown"
                    if uncertain else classify_provider_error(response.status_code,code,"provider_submission_rejected",numeric_codes=False))
            if not await self.store.update_media_job(job["id"], self.owner, job["generation"], status="running",
                    phase="provider_polling", provider_job_id=task_id):
                return ProviderResult("failed", provider_job_id=task_id, error="media_job_lease_lost")
            job["provider_job_id"] = task_id
            event("media.provider.submitted", job_id=job["id"], provider="tripo",
                provider_job_id=task_id)
        poll_seconds = float(self.settings.tripo_poll_seconds)
        async for last in _poll_window(job, poll_seconds, self.settings.tripo_task_timeout_seconds):
            try:
                async with await self._client() as client:
                    response = await client.get(urljoin(base, "tasks/" + task_id), headers=headers)
                if response.status_code == 429:
                    if last:
                        return _unresolved(task_id)
                    delay = self._tripo_retry_delay(response, 0)
                    return ProviderResult("pending",provider_job_id=task_id,
                        error_code="provider_rate_limited",retry_after_seconds=delay)
                if not response.is_success:
                    return _unresolved(task_id) if last else ProviderResult("pending",provider_job_id=task_id)
                body = response.json()
            except (httpx.TimeoutException, httpx.TransportError, ValueError):
                return _unresolved(task_id) if last else ProviderResult("pending",provider_job_id=task_id)
            data = body.get("data") if isinstance(body, dict) else None
            if not isinstance(data, dict):
                return _unresolved(task_id) if last else ProviderResult("pending",provider_job_id=task_id)
            if _mismatched(data, task_id, "task_id"):
                return _unresolved(task_id)
            status = str(data.get("status") or "").lower()
            progress = data.get("progress")
            if status == "success":
                output = data.get("output") or {}
                if not isinstance(output,dict) or body.get("code") not in (None, 0, "0"):
                    return _unresolved(task_id)
                model_url = _url(output.get("model_url"))
                preview_url = str(output.get("rendered_image_url") or output.get("generated_image_url") or "")
                if not model_url:
                    return ProviderResult("failed", provider_job_id=task_id,
                        error="tripo_result_model_missing")
                parameters = job.get("parameters", {})
                target = (str(parameters.get("target_format") or "GLB").upper()
                    if job.get("generation_mode") == "convert_model"
                    else "FBX" if parameters.get("quad") else "GLB")
                suffix = urlsplit(model_url).path.rsplit(".", 1)[-1].lower()
                target = {"glb": "GLB", "gltf": "GLTF", "fbx": "FBX", "obj": "OBJ",
                    "stl": "STL", "usdz": "USDZ", "3mf": "3MF"}.get(suffix, target)
                extension = {"GLB": "glb", "GLTF": "gltf", "FBX": "fbx", "USDZ": "usdz",
                    "OBJ": "obj", "STL": "stl", "3MF": "3mf"}.get(target, "glb")
                expected = "model3d" if target == "GLB" else "model3d:" + target.lower()
                outputs = [{"role": "primary", "filename": f"model-{job['id'][:8]}.{extension}",
                    "url": self._validated_tripo_output_url(model_url), "kind": expected}]
                if preview_url:
                    suffix = urlsplit(preview_url).path.rsplit(".", 1)[-1].lower()
                    preview_extension = suffix if suffix in {"png", "jpg", "jpeg", "webp"} else "png"
                    outputs.append({"role": "preview", "filename": f"preview-{job['id'][:8]}.{preview_extension}",
                        "url": self._validated_tripo_output_url(preview_url), "kind": "image"})
                credits = data.get("credits_consumed")
                return ProviderResult("success", provider_job_id=task_id, outputs=outputs,
                    credits_consumed=float(credits) if isinstance(credits, (int, float)) else None)
            if status in {"failed", "cancelled", "canceled", "banned", "expired"}:
                code = re.sub(r"[^A-Za-z0-9_.-]", "_", str(data.get("error_code") or "unknown"))[:80]
                return ProviderResult("failed", provider_job_id=task_id,
                    error="tripo_provider_failed:" + code,
                    error_code={"expired":"provider_job_expired","banned":"provider_content_policy_rejected"
                        }.get(status,classify_provider_error(200,code,numeric_codes=False)))
            await self.store.update_media_job(job["id"], self.owner, job["generation"], status="running",
                phase="provider_polling", provider_job_id=task_id,
                progress=progress if isinstance(progress, int) else None)
        return _unresolved(task_id)

    @staticmethod
    def _unwrap_provider_media(data: bytes, reported: str, expected_kind: str,
                               maximum: int) -> tuple[bytes, str]:
        normalized = reported.split(";", 1)[0].strip().lower()
        if expected_kind != "audio" or normalized not in {"application/x-tar", "application/tar"}:
            return data, reported
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
                members = archive.getmembers()
                if len(members) > 64:
                    raise ValueError("provider_audio_archive_too_many_members")
                extensions = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".flac": "audio/flac",
                    ".m4a": "audio/mp4", ".mp4": "audio/mp4", ".ogg": "audio/ogg",
                    ".webm": "audio/webm"}
                candidates = [member for member in members if member.isfile()
                    and os.path.splitext(member.name)[1].lower() in extensions]
                if len(candidates) != 1:
                    raise ValueError("provider_audio_archive_requires_one_audio_file")
                member = candidates[0]
                if member.size <= 0 or member.size > maximum:
                    raise ValueError("provider_audio_archive_member_too_large")
                stream = archive.extractfile(member)
                if stream is None:
                    raise ValueError("provider_audio_archive_member_missing")
                payload = stream.read(maximum + 1)
                if len(payload) != member.size or len(payload) > maximum:
                    raise ValueError("provider_audio_archive_member_size_mismatch")
                return payload, extensions[os.path.splitext(member.name)[1].lower()]
        except tarfile.TarError as exc:
            raise ValueError("provider_audio_archive_invalid") from exc

    @staticmethod
    def _validated_mime(data: bytes, reported: str, expected_kind: str) -> str:
        model_format = expected_kind.split(":", 1)[1].upper() if expected_kind.startswith("model3d:") else "GLB"
        detected = ""
        if data.startswith(b"\xff\xd8\xff"):
            detected = "image/jpeg"
        elif data.startswith(b"\x89PNG\r\n\x1a\n"):
            detected = "image/png"
        elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            detected = "image/webp"
        elif data.startswith(b"RIFF") and data[8:12] == b"WAVE":
            detected = "audio/wav"
        elif data.startswith(b"fLaC"):
            detected = "audio/flac"
        elif data.startswith(b"OggS"):
            detected = "audio/ogg"
        elif data.startswith(b"ID3") or (len(data) >= 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
            detected = "audio/mpeg"
        elif len(data) >= 12 and data[4:8] == b"ftyp":
            detected = "audio/mp4" if expected_kind == "audio" else "video/mp4"
        elif data.startswith(b"\x1a\x45\xdf\xa3"):
            detected = "audio/webm" if expected_kind == "audio" else "video/webm"
        elif data.startswith(b"glTF"):
            detected = "model/gltf-binary"
        elif expected_kind.startswith("model3d"):
            stripped = data.lstrip()
            if data.startswith(b"Kaydara FBX Binary") or stripped.startswith(b"; FBX"):
                detected = "application/vnd.autodesk.fbx"
            elif model_format == "OBJ" and data.startswith(b"PK\x03\x04"):
                detected = "model/obj+zip"
            elif model_format == "OBJ" and re.search(rb"(?m)^(?:v|vn|vt|f)\s+", data[:65536]):
                detected = "model/obj"
            elif model_format == "STL" and (stripped.startswith(b"solid ") or len(data) >= 84):
                detected = "model/stl"
            elif model_format in {"USDZ", "3MF", "GLTF"} and data.startswith(b"PK\x03\x04"):
                detected = {"USDZ": "model/vnd.usdz+zip", "3MF": "model/3mf",
                    "GLTF": "model/gltf+zip"}[model_format]
            elif model_format == "GLTF" and stripped.startswith(b"{") and b'"asset"' in data[:4096]:
                detected = "model/gltf+json"
        prefix = "model/" if expected_kind.startswith("model3d") else expected_kind + "/"
        if expected_kind.startswith("model3d") and detected:
            return detected
        if detected.startswith(prefix):
            return detected
        normalized = reported.split(";", 1)[0].strip().lower()
        if normalized.startswith(prefix):
            return normalized
        if expected_kind.startswith("model3d"):
            raise ValueError("provider_result_mime_mismatch")
        try:
            with av.open(io.BytesIO(data)) as container:
                stream_types = {stream.type for stream in container.streams}
                formats = set(container.format.name.split(","))
            if expected_kind in stream_types:
                if expected_kind == "audio" and "mp3" in formats:
                    return "audio/mpeg"
                if expected_kind == "audio" and formats.intersection({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}):
                    return "audio/mp4"
                if expected_kind == "video" and formats.intersection({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}):
                    return "video/mp4"
                if "webm" in formats:
                    return expected_kind + "/webm"
        except (av.error.FFmpegError, ValueError):
            pass
        raise ValueError("provider_result_mime_mismatch")

    def _output_host_allowed(self,host:str)->bool:
        host=normalize_host(host)
        return any(host==rule.lower().lstrip("*.") or rule.startswith("*.") and
            host.endswith("."+rule[2:].lower()) for rule in self.settings.provider_output_allowlist)

    async def _resolve_output(self,host:str,port:int)->str:
        rows=await asyncio.get_running_loop().getaddrinfo(host,port,type=socket.SOCK_STREAM)
        addresses={row[4][0] for row in rows}
        if not addresses or any(not public_address(value) for value in addresses):
            raise ValueError("provider_output_destination_not_public")
        return sorted(addresses)[0]

    @staticmethod
    def _pinned_url(parsed,address:str)->str:
        authority=f"[{address}]" if ":" in address else address
        if parsed.port and parsed.port!=443:authority+=":"+str(parsed.port)
        return parsed._replace(netloc=authority).geturl()

    def _validated_mime_file(self,path:Path,reported:str,expected_kind:str)->str:
        with path.open("rb") as stream:head=stream.read(65536)
        try:return self._validated_mime(head,reported,expected_kind)
        except ValueError:
            if expected_kind.startswith("model3d"):raise
            try:
                with av.open(str(path)) as container:
                    stream_types={stream.type for stream in container.streams};formats=set(container.format.name.split(","))
                if expected_kind not in stream_types:raise ValueError("provider_result_mime_mismatch")
                if expected_kind=="audio" and "mp3" in formats:return "audio/mpeg"
                if formats.intersection({"mov","mp4","m4a","3gp","3g2","mj2"}):return expected_kind+"/mp4"
                if "webm" in formats:return expected_kind+"/webm"
            except (av.error.FFmpegError,ValueError) as exc:
                raise ValueError("provider_result_mime_mismatch") from exc
            raise ValueError("provider_result_mime_mismatch")

    def _extract_audio_archive(self,path:Path,maximum:int)->Path:
        target_path=None
        try:
            with tarfile.open(path,"r:*") as archive:
                members=archive.getmembers()
                extensions={".mp3",".wav",".flac",".m4a",".mp4",".ogg",".webm"}
                candidates=[member for member in members if member.isfile()
                    and os.path.splitext(member.name)[1].lower() in extensions]
                if len(members)>64 or len(candidates)!=1 or candidates[0].size>maximum:
                    raise ValueError("provider_audio_archive_invalid")
                source=archive.extractfile(candidates[0])
                with NamedTemporaryFile(dir=self.staging_root,prefix=self.stage_prefix,delete=False) as target:
                    target_path=Path(target.name)
                    copied=0
                    while chunk:=source.read(1024*1024):
                        copied+=len(chunk)
                        if copied>maximum:raise ValueError("provider_result_too_large")
                        target.write(chunk)
                    target.flush();os.fsync(target.fileno());return target_path
        except BaseException as exc:
            if target_path:target_path.unlink(missing_ok=True)
            if isinstance(exc,tarfile.TarError):raise ValueError("provider_audio_archive_invalid") from exc
            raise

    async def _output_request(self, client, parsed, headers):
        host = normalize_host(parsed.hostname)
        address = await self._resolve_output(host, 443)
        request = client.build_request("GET", self._pinned_url(parsed, address),
            headers={"Host":host, "Accept-Encoding":"identity", **headers},
            extensions={"sni_hostname":host})
        return await client.send(request, stream=True)

    async def _download_ranges(self, client, parsed, stream, total, etag):
        # Each lane owns a disjoint span. A dropped stream resumes at the
        # first unwritten byte, only for the same strong entity tag.
        async def lane(offset, end):
            stalled = 0
            while offset < end:
                before = offset
                try:
                    async with self.output_connections:
                        async with asyncio.timeout(90):
                            response = await self._output_request(client, parsed, {
                                "Range": f"bytes={offset}-{end-1}", "If-Match": etag})
                            try:
                                headers = response.headers
                                if response.status_code == 200 and headers.get("etag") == etag:
                                    raise RangeNotSupported
                                if (response.status_code != 206 or headers.get("etag") != etag
                                        or headers.get("content-range") != f"bytes {offset}-{end-1}/{total}"
                                        or headers.get("content-encoding","identity") != "identity"
                                        or headers.get("content-length",str(end-offset)) != str(end-offset)):
                                    raise httpx.RemoteProtocolError("provider_output_range_mismatch")
                                async for chunk in response.aiter_raw():
                                    if offset + len(chunk) > end:
                                        raise ValueError("provider_output_range_overflow")
                                    if os.pwrite(stream.fileno(), chunk, offset) != len(chunk):
                                        raise OSError("provider_output_short_write")
                                    offset += len(chunk)
                            finally:
                                await response.aclose()
                    if offset < end:
                        raise httpx.ReadError("provider_output_incomplete")
                except (httpx.NetworkError, httpx.TimeoutException, TimeoutError):
                    stalled = stalled + 1 if before == offset else 0
                    if stalled >= 16:
                        raise
                    if offset < end:
                        await asyncio.sleep(random.uniform(.5, min(8, 1 + stalled)))
        width = (total + 3) // 4
        tasks = [asyncio.create_task(lane(start, min(start+width,total)))
            for start in range(0, total, width)]
        try:
            async with asyncio.timeout(7200):
                await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        if os.fstat(stream.fileno()).st_size != total:
            raise httpx.ReadError("provider_output_incomplete")
        stream.seek(0)
        return await asyncio.to_thread(hashlib.file_digest, stream, "sha256")

    async def _download(self, url: str, *, expected_kind: str) -> DownloadedMedia:
        self._prepare_staging()
        maximum=(getattr(self.settings,"tripo_max_output_bytes",512*1024*1024)
            if expected_kind.startswith("model3d") else getattr(self.settings,"max_artifact_bytes",2*1024*1024*1024))
        current=url;temporary=None
        allow_ranges=True
        try:
            async with await self._client() as client:
                for _ in range(6):
                    parsed=urlsplit(current)
                    if (parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password
                            or parsed.fragment or (parsed.port or 443)!=443
                            or not self._output_host_allowed(parsed.hostname)):
                        raise ValueError("invalid_provider_result_url")
                    response=await self._output_request(client, parsed, {})
                    if response.is_redirect:
                        location=response.headers.get("location","");await response.aclose()
                        if not location:raise ValueError("provider_output_redirect_invalid")
                        current=urljoin(current,location);continue
                    try:
                        response.raise_for_status()
                        headers=response.headers
                        raw=headers.get("content-length")
                        total=int(raw) if raw else None
                        if total is not None and total>maximum:
                            raise ValueError("provider_result_too_large")
                        reported=headers.get("content-type","application/octet-stream")
                        etag=headers.get("etag","")
                        ranged=(allow_ranges and response.status_code==200 and total is not None and total>=8*1024**2
                            and headers.get("accept-ranges","").lower()=="bytes"
                            and headers.get("content-encoding","identity")=="identity"
                            and re.fullmatch(r'"[!#-~]{1,200}"',etag))
                        digest=hashlib.sha256();size=0
                        with NamedTemporaryFile(dir=self.staging_root,prefix=self.stage_prefix,delete=False) as stream:
                            temporary=Path(stream.name)
                            if ranged:
                                await response.aclose()
                                try:
                                    digest=await self._download_ranges(client,parsed,stream,total,etag)
                                except RangeNotSupported:
                                    allow_ranges=False
                                    temporary.unlink(missing_ok=True)
                                    continue
                                size=total
                            else:
                                async for chunk in response.aiter_raw():
                                    size+=len(chunk)
                                    if size>maximum:raise ValueError("provider_result_too_large")
                                    stream.write(chunk);digest.update(chunk)
                                if total is not None and size!=total:
                                    raise httpx.ReadError("provider_output_incomplete")
                            stream.flush();os.fsync(stream.fileno())
                    finally:await response.aclose()
                    if expected_kind=="audio" and reported.split(";",1)[0].lower() in {
                            "application/x-tar","application/tar"}:
                        extracted=await asyncio.to_thread(self._extract_audio_archive,temporary,maximum)
                        temporary.unlink(missing_ok=True);temporary=extracted
                        size=temporary.stat().st_size
                        with temporary.open("rb") as source:digest=hashlib.file_digest(source,"sha256")
                        reported="application/octet-stream"
                    mime=await asyncio.to_thread(self._validated_mime_file,temporary,reported,expected_kind)
                    return DownloadedMedia(temporary,size,digest.hexdigest(),mime)
                raise ValueError("provider_output_redirect_limit")
        except BaseException:
            if temporary:temporary.unlink(missing_ok=True)
            raise
