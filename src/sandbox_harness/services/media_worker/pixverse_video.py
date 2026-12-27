"""PixVerse V7 transport using the China OpenAPI and a host-only credential."""
from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from sandbox_harness.common.contracts.media_provider import ProviderResult
from sandbox_harness.common.observability.http import observed_async_client


CREATE_PATHS = {"text_to_video": "/openapi/v2/video/text/generate",
                "first_frame": "/openapi/v2/video/img/generate",
                "multimodal_reference": "/openapi/v2/video/fusion/generate"}
REFERENCE_FIELDS = {"image": ("image_references", "img_id"),
                    "video": ("video_references", "video_media_id"),
                    "audio": ("audio_references", "audio_media_id")}


class PixVerseV7Provider:
    def __init__(self, settings, catalog, reference_publisher, reference_url, downloader):
        self.settings = settings
        self.catalog = catalog
        self.reference_publisher = reference_publisher
        self.reference_url = reference_url
        self.downloader = downloader
        base = str(getattr(settings, "pixverse_base_url", "https://app-api.pixverseai.cn")).rstrip("/")
        parsed = urlsplit(base)
        if parsed.scheme != "https" or parsed.netloc != "app-api.pixverseai.cn" or parsed.path or parsed.query or parsed.fragment:
            raise ValueError("pixverse_base_url_invalid")
        self.base_url = base

    @staticmethod
    def _headers():
        key = os.environ.get("SANDBOX_HARNESS_PIXVERSE_API_KEY", "")
        return {"API-KEY": key, "Ai-trace-id": str(uuid.uuid4())}

    @staticmethod
    def _decode(response):
        try:
            body = response.json()
        except (TypeError, ValueError):
            return None, None
        if not isinstance(body, dict) or type(body.get("ErrCode")) is not int:
            return None, None
        return body["ErrCode"], body.get("Resp") if isinstance(body.get("Resp"), dict) else None

    @staticmethod
    def _error(status, code):
        if code in {10001, 10002, 10003, 10004, 10005}:
            return "provider_authentication_failed"
        if code == 500090:
            return "provider_balance_insufficient"
        if code == 500020:
            return "provider_permission_denied"
        if code in {500052, 500054, 500063}:
            return "provider_content_policy_rejected"
        if status in {401,403}:
            return "provider_authentication_failed"
        if code in {500044, 712008} or status == 429:
            return "provider_rate_limited"
        if code in {400011, 400013, 400017, 400018, 400019, 400032, 500030,
                    500031, 500032, 500033, 500047, 500058} or status in {400, 422}:
            return "provider_input_invalid"
        if code in {500069, 500100} or status >= 500:
            return "provider_service_unavailable"
        return "provider_result_invalid"

    async def _client(self):
        return observed_async_client("media-provider", base_url=self.base_url,
            timeout=httpx.Timeout(60, connect=10), follow_redirects=False, trust_env=False)

    async def prepare(self, job):
        if not os.environ.get("SANDBOX_HARNESS_PIXVERSE_API_KEY"):
            return ProviderResult("failed", error_code="provider_authentication_failed")
        if not job.get("references"):
            job["_pixverse_refs"] = []
            return None
        # Publication is content-addressed. Provider uploads may be repeated
        # after a crash; generation is never replayed after an uncertain create.
        published = await self.reference_publisher.prepare(job, require_ark=False)
        uploaded = []
        for item in published:
            kind = item["kind"]
            path = "/openapi/v2/image/upload" if kind == "image" else "/openapi/v2/media/upload"
            field = "image_url" if kind == "image" else "file_url"
            source = await self.reference_url(item)
            try:
                async with await self._client() as client:
                    response = await client.post(path, headers=self._headers(),
                        files={field: (None, source)})
            except httpx.HTTPError:
                return ProviderResult("pending", error_code="provider_service_unavailable")
            code, payload = self._decode(response)
            if code != 0 or not response.is_success:
                error = self._error(response.status_code, code)
                return ProviderResult("pending" if error in {"provider_rate_limited", "provider_service_unavailable"}
                    else "failed", error_code=error)
            identity = payload.get("img_id" if kind == "image" else "media_id") if payload else None
            if type(identity) is not int or identity <= 0:
                return ProviderResult("failed", error_code="provider_result_invalid")
            uploaded.append({"kind": kind, "role": item["role"], "id": identity})
        job["_pixverse_refs"] = uploaded
        return None

    async def submit(self, job):
        mode = job.get("generation_mode") or "text_to_video"
        payload = self.catalog.provider_parameters("video", job["model"],
            job["parameters"], generation_mode=mode)
        references = job.get("_pixverse_refs", [])
        if mode == "first_frame":
            payload["img_id"] = references[0]["id"]
        elif mode == "multimodal_reference":
            for item in references:
                field, identity = REFERENCE_FIELDS[item["kind"]]
                payload.setdefault(field, []).append({identity: item["id"]})
        try:
            async with await self._client() as client:
                response = await client.post(CREATE_PATHS[mode], headers=self._headers(), json=payload)
        except httpx.HTTPError:
            return ProviderResult("unknown", error_code="provider_submission_outcome_unknown")
        code, data = self._decode(response)
        identity = data.get("video_id") if data else None
        if (response.is_success and code == 0 and type(identity) is int
                and 0 < identity < 10**20):
            return ProviderResult("accepted", provider_job_id=str(identity))
        # An internal error or a contradictory receipt cannot prove rejection.
        error = self._error(response.status_code, code)
        if (identity is not None or response.status_code >= 500 or code == 0
                or error in {"provider_service_unavailable", "provider_result_invalid"}):
            return ProviderResult("unknown", error_code="provider_submission_outcome_unknown")
        if error == "provider_rate_limited":
            if job.get("generation", 1) >= 6:
                return ProviderResult("failed", error_code="provider_rate_limit_exhausted")
            return ProviderResult("pending", error_code=error)
        return ProviderResult("failed", error_code=error)

    async def poll(self, job):
        identity = str(job["provider_job_id"])
        if not re.fullmatch(r"[1-9][0-9]{0,19}", identity):
            return ProviderResult("failed", error_code="provider_result_invalid")
        def deferred(code):
            started = job.get("provider_started_at")
            if isinstance(started, str):
                started = datetime.fromisoformat(started)
            if isinstance(started, datetime):
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                if (datetime.now(timezone.utc)-started).total_seconds() >= self.settings.video_task_timeout_seconds:
                    return ProviderResult("unknown", provider_job_id=identity,
                        error_code="provider_result_unresolved")
            return ProviderResult("pending", provider_job_id=identity, error_code=code)

        try:
            async with await self._client() as client:
                response = await client.get("/openapi/v2/video/result/" + identity,
                    headers=self._headers())
        except httpx.HTTPError:
            return deferred("provider_poll_unavailable")
        code, data = self._decode(response)
        if code != 0 or not response.is_success or data is None:
            error = self._error(response.status_code, code)
            if error in {"provider_rate_limited", "provider_service_unavailable"}:
                return deferred("provider_poll_unavailable")
            return ProviderResult("unknown", provider_job_id=identity,
                error_code="provider_result_unresolved")
        state = data.get("status")
        returned_ids = [data[k] for k in ("id", "video_id") if k in data]
        if (type(state) is not int or not returned_ids or any(type(value) is not int or str(value) != identity
                                         for value in returned_ids)):
            return ProviderResult("unknown", provider_job_id=identity,
                error_code="provider_result_unresolved")
        if state in {3, 4, 5, 9, 10}:
            return deferred("provider_poll_deferred")
        if state == 7:
            return ProviderResult("failed", provider_job_id=identity,
                error_code="provider_content_policy_rejected")
        if state == 8:
            return ProviderResult("failed", provider_job_id=identity,
                error_code="provider_processing_failed")
        if state == 0:
            return ProviderResult("failed", provider_job_id=identity,
                error_code="provider_job_expired")
        if state == 1:
            video = data.get("url")
            try:
                parsed = urlsplit(video) if isinstance(video, str) else None
                valid = bool(parsed and parsed.scheme == "https" and parsed.hostname
                    and parsed.username is None and parsed.port in (None,443) and parsed.path
                    and not any(char.isspace() for char in video))
            except ValueError:
                valid = False
            return ProviderResult("success" if valid else "failed", url=video if valid else "",
                provider_job_id=identity, error_code="" if valid else "provider_result_invalid")
        return ProviderResult("unknown", provider_job_id=identity,
            error_code="provider_result_unresolved")

    async def cancel(self, job):
        # PixVerse does not document cancellation for this endpoint. Observe
        # the accepted task to terminal state before acknowledging cancellation.
        result = await self.poll(job)
        if result.status in {"success", "failed"}:
            return ProviderResult("cancelled", provider_job_id=job["provider_job_id"])
        return ProviderResult("pending", provider_job_id=job["provider_job_id"],
            error_code="provider_cancel_outcome_unknown")

    async def download(self, job, output, *, staging_root, prefix, maximum_bytes):
        return await self.downloader(output["url"], expected_kind="video")
