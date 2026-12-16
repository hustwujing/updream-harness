"""PixVerse V7 through the configured DashScope-compatible video endpoint."""
from __future__ import annotations

import os
import re

import httpx

from sandbox_harness.common.contracts.media_provider import ProviderResult
from sandbox_harness.common.observability.http import observed_async_client
from sandbox_harness.services.media_worker.media_errors import classify_provider_error


MODELS = {"text_to_video": "pixverse/pixverse-v7-t2v",
          "first_frame": "pixverse/pixverse-v7-it2v",
          "multimodal_reference": "pixverse/pixverse-v7-r2v"}
MEDIA_TYPES = {"image": "image_url", "video": "video_url", "audio": "audio_url"}


class PixVerseV7Provider:
    def __init__(self, settings, catalog, reference_publisher, reference_url, downloader):
        self.settings = settings
        self.catalog = catalog
        self.reference_publisher = reference_publisher
        self.reference_url = reference_url
        self.downloader = downloader

    @staticmethod
    def _headers():
        key = os.environ.get("SANDBOX_HARNESS_UPSTREAM_VIDEO_KEY", "")
        return {"Authorization": "Bearer " + key, "Content-Type": "application/json",
                "X-DashScope-Async": "enable"}

    @staticmethod
    def _body(response):
        try:
            value = response.json()
            return value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            return {}

    async def _client(self):
        return observed_async_client("media-provider", timeout=httpx.Timeout(60, connect=10),
            follow_redirects=False, trust_env=False)

    async def prepare(self, job):
        if not os.environ.get("SANDBOX_HARNESS_UPSTREAM_VIDEO_KEY"):
            return ProviderResult("failed", error_code="provider_authentication_failed")
        if not job.get("references"):
            job["_pixverse_media"] = []
            return None
        published = await self.reference_publisher.prepare(job, require_ark=False)
        job["_pixverse_media"] = [{"type": MEDIA_TYPES[item["kind"]],
            "url": await self.reference_url(item)} for item in published]
        return None

    async def submit(self, job):
        mode = job.get("generation_mode") or "text_to_video"
        parameters = self.catalog.provider_parameters("video", job["model"],
            job["parameters"], generation_mode=mode)
        payload = {"model": MODELS[mode],
            "input": {"prompt": job["parameters"].get("prompt", "")},
            "parameters": parameters}
        if job.get("_pixverse_media"):
            payload["input"]["media"] = job["_pixverse_media"]
        try:
            async with await self._client() as client:
                response = await client.post(self.settings.dashscope_video_create_url,
                    headers=self._headers(), json=payload)
        except httpx.HTTPError:
            return ProviderResult("unknown", error_code="provider_submission_outcome_unknown")
        body = self._body(response)
        output = body.get("output") if isinstance(body.get("output"), dict) else {}
        identity = output.get("task_id")
        code = output.get("code") or body.get("code")
        if response.is_success and not code and isinstance(identity, str) and identity:
            return ProviderResult("accepted", provider_job_id=identity)
        if (response.is_success and not code) or (response.status_code >= 500 and not code):
            return ProviderResult("unknown", error_code="provider_submission_outcome_unknown")
        error = classify_provider_error(response.status_code, code)
        return ProviderResult("pending" if error == "provider_rate_limited" else "failed",
            error_code=error)

    async def poll(self, job):
        identity = str(job["provider_job_id"])
        if not re.fullmatch(r"[A-Za-z0-9-]{8,160}", identity):
            return ProviderResult("failed", error_code="provider_result_invalid")
        url = self.settings.dashscope_video_task_url.rstrip("/") + "/" + identity
        try:
            async with await self._client() as client:
                response = await client.get(url, headers={"Authorization": self._headers()["Authorization"]})
        except httpx.HTTPError:
            return ProviderResult("pending", provider_job_id=identity,
                error_code="provider_poll_unavailable")
        body = self._body(response)
        output = body.get("output") if isinstance(body.get("output"), dict) else {}
        code = output.get("code") or body.get("code")
        state = str(output.get("task_status") or "").upper()
        if state in {"FAILED", "CANCELED", "CANCELLED"}:
            message = str(output.get("message") or "")
            error = "provider_permission_denied" if "not activated" in message.lower() else classify_provider_error(
                response.status_code, code)
            return ProviderResult("failed", provider_job_id=identity, error_code=error)
        if not response.is_success or code:
            error = classify_provider_error(response.status_code, code)
            return ProviderResult("pending" if error in {"provider_rate_limited", "provider_service_unavailable"}
                else "unknown", provider_job_id=identity, error_code=error)
        if state in {"PENDING", "RUNNING"}:
            return ProviderResult("pending", provider_job_id=identity,
                error_code="provider_poll_deferred")
        if state == "SUCCEEDED":
            video = output.get("video_url")
            if not video and isinstance(output.get("results"), list):
                video = next((item.get("video_url") for item in output["results"]
                    if isinstance(item, dict) and isinstance(item.get("video_url"), str)), None)
            return ProviderResult("success" if isinstance(video, str) and video.startswith("https://") else "failed",
                url=video if isinstance(video, str) else "", provider_job_id=identity,
                error_code="" if isinstance(video, str) and video.startswith("https://") else "provider_result_invalid")
        return ProviderResult("unknown", provider_job_id=identity,
            error_code="provider_result_unresolved")

    async def cancel(self, job):
        # The selected route has no cancellation endpoint. Observe the accepted
        # task until it terminates before acknowledging local cancellation.
        result = await self.poll(job)
        if result.status in {"success", "failed"}:
            return ProviderResult("cancelled", provider_job_id=job["provider_job_id"])
        return ProviderResult("pending", provider_job_id=job["provider_job_id"],
            error_code="provider_cancel_outcome_unknown")

    async def download(self, job, output, *, staging_root, prefix, maximum_bytes):
        return await self.downloader(output["url"], expected_kind="video")
