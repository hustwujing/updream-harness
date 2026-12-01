#!/usr/bin/env python3
"""Verify immutable ranged checkpoint download on one isolated Ali sandbox."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import tarfile
import time
import uuid

from dotenv import dotenv_values
import httpx

from sandbox_harness.common.configuration.config import load_settings
from sandbox_harness.common.contracts.domain import Harness
from sandbox_harness.common.contracts.sandbox_contracts import SandboxCreateRequest, SandboxScope
from sandbox_harness.common.sandbox.sandbox_factory import (
    build_profile_resolver, build_sandbox_backend, primary_provider_releases)
from sandbox_harness.common.sandbox.runtime import RuntimeClient


ROOT = Path(__file__).resolve().parents[1]
PRIVATE_DOMAIN = "cn-shanghai-vpc.sandbox.aliyuncs.com"
PROBE_BYTES = 20 * 1024 * 1024


class DropOneRange(httpx.AsyncBaseTransport):
    def __init__(self):
        self.inner = httpx.AsyncHTTPTransport()
        self.dropped = False
        self.ranges: list[str] = []
        self.posts = 0
        self.deletes = 0
        self.injected_range = ""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        snapshot = "/v1/checkpoint/snapshots/" in request.url.path
        if snapshot and request.method == "POST":
            self.posts += 1
        if snapshot and request.method == "DELETE":
            self.deletes += 1
        if snapshot and request.method == "GET":
            self.ranges.append(request.headers.get("range", ""))
        response = await self.inner.handle_async_request(request)
        if snapshot and request.method == "GET" and response.status_code == 206 and not self.dropped:
            self.dropped = True
            self.injected_range = request.headers["range"]
            original = response.stream

            class Interrupted(httpx.AsyncByteStream):
                async def __aiter__(self):
                    async for chunk in original:
                        yield chunk[:min(len(chunk), 32768)]
                        raise httpx.ReadError("injected checkpoint range interruption", request=request)

                async def aclose(self):
                    await original.aclose()

            response.stream = Interrupted()
        return response

    async def aclose(self) -> None:
        await self.inner.aclose()


async def run(args) -> dict:
    for key, value in dotenv_values(args.env_file).items():
        if value is not None:
            os.environ[key] = value
    settings = load_settings().model_copy(update={
        "aliyun_sandbox_data_domain": PRIVATE_DOMAIN,
        "runtime_code_bundle_digest": args.code_digest,
    })
    if settings.backend != "aliyun":
        raise ValueError("aliyun_backend_required")
    backend = build_sandbox_backend(settings)
    run_id = uuid.uuid4().hex[:12]
    backend.namespace = settings.namespace + "-checkpoint-download-" + run_id
    stage_root = settings.data_root / "tmp" / ("checkpoint-download-" + run_id)
    stage_root.mkdir(mode=0o700)
    transport = DropOneRange()
    runtime = RuntimeClient(backend=backend,
        bundle_dir=settings.runtime_bundle_dir,
        default_bundle_digest=settings.runtime_bundle_digest,
        code_bundle_dir=settings.runtime_code_bundle_dir,
        default_code_bundle_digest=args.code_digest,
        checkpoint_download_concurrency=settings.runtime_checkpoint_download_concurrency,
        checkpoint_download_timeout_seconds=settings.runtime_checkpoint_download_timeout_seconds,
        transport=transport, staging_root=stage_root)
    sandbox = staged = None
    deleted = False
    try:
        releases = primary_provider_releases(settings, "aliyun")
        resolver = build_profile_resolver(settings, backend, releases)
        release = releases[Harness.CODEX]
        request = SandboxCreateRequest(harness=Harness.CODEX,
            profile=resolver.resolve(Harness.CODEX, release.ref,
                profile_id="primary-full-cpu-codex", revision=release.revision),
            environment={}, ttl_seconds=600, allocation_id="download-" + run_id)
        sandbox = await backend.create(request)
        endpoint = await backend.endpoint(sandbox, 8080)
        if not endpoint.url.endswith(PRIVATE_DOMAIN):
            raise AssertionError("private_data_endpoint_not_selected")
        await runtime.prepare(sandbox)
        handle = await backend.client.connect(sandbox.id)
        created = await handle.commands.run(
            "mkdir -p /workspace/project/work && "
            "dd if=/dev/zero of=/workspace/project/work/checkpoint-probe.bin "
            "bs=1M count=20 status=none", timeout=60)
        if created.exit_code != 0:
            raise AssertionError("checkpoint_probe_file_creation_failed")
        started = time.monotonic()
        staged = await runtime.checkpoint(sandbox, maximum=settings.max_checkpoint_bytes)
        elapsed = time.monotonic() - started
        with tarfile.open(staged.path, "r") as archive:
            member = archive.getmember("project/work/checkpoint-probe.bin")
            if member.size != PROBE_BYTES:
                raise AssertionError("checkpoint_probe_member_size_mismatch")
        ranges = Counter(transport.ranges)
        if (not transport.dropped or transport.posts != 1 or transport.deletes != 1
                or ranges[transport.injected_range] < 2
                or any(count > settings.runtime_request_retry_attempts
                    for count in ranges.values())):
            raise AssertionError("checkpoint_range_retry_contract_failed")
        return {"status": "passed", "run_id": run_id,
            "revision": subprocess.check_output(["git", "rev-parse", "HEAD"],
                cwd=ROOT, text=True).strip(),
            "runtime_code_digest": args.code_digest,
            "checkpoint_bytes": staged.size,
            "elapsed_seconds": round(elapsed, 3),
            "range_requests": len(transport.ranges),
            "retried_ranges": sum(count > 1 for count in ranges.values()),
            "single_snapshot_created": True,
            "single_snapshot_deleted": True,
            "private_endpoint": True}
    finally:
        if staged is not None:
            staged.remove()
        if sandbox is not None:
            await backend.delete(sandbox)
            owned = await backend.list_owned(SandboxScope(backend.namespace))
            deleted = all(item.id != sandbox.id for item in owned)
        await backend.aclose()
        await transport.aclose()
        if stage_root.exists():
            stage_root.rmdir()
        if sandbox is not None and not deleted:
            raise AssertionError("checkpoint_probe_sandbox_not_deleted")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path,
        default=ROOT / ".data/config/platform.env")
    parser.add_argument("--code-digest", required=True)
    parser.add_argument("--report", type=Path,
        default=ROOT / ".data/evidence/checkpoint-download-real.json")
    args = parser.parse_args()
    result = asyncio.run(run(args))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
