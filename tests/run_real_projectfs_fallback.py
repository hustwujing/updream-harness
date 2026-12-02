#!/usr/bin/env python3
"""PF07: real Ali structured ProjectFS mount failure and explicit eager fallback."""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid

from run_real_parallel_protocol import load_platform_settings
from sandbox_harness.common.contracts.domain import Harness
from sandbox_harness.common.contracts.sandbox_contracts import SandboxCreateRequest
from sandbox_harness.common.sandbox.runtime import RuntimeClient
from sandbox_harness.common.sandbox.sandbox_factory import (
    build_profile_resolver,build_sandbox_backend,primary_provider_releases)


def fallback_namespace(identity:str)->str:
    return 'pfprobe-'+hashlib.sha256(identity.encode()).hexdigest()[:20]


def request(settings,backend,identity):
    releases=primary_provider_releases(settings,"aliyun");release=releases[Harness.CODEX]
    profile=build_profile_resolver(settings,backend,releases).resolve(
        Harness.CODEX,release.ref,profile_id="primary-full-cpu-codex",revision=release.revision)
    return SandboxCreateRequest(harness=Harness.CODEX,profile=profile,environment={},
        ttl_seconds=min(900,settings.sandbox_timeout_seconds),allocation_id=identity)


async def main():
    parser=argparse.ArgumentParser();parser.add_argument("--base-url",default="")
    parser.add_argument("--report",default=".data/evidence/projectfs-fallback-real.json")
    args=parser.parse_args();settings=load_platform_settings();identity=uuid.uuid4().hex
    settings=settings.model_copy(update={"namespace":fallback_namespace(identity)})
    backend=build_sandbox_backend(settings);runtime=RuntimeClient(backend=backend,
        bundle_dir=settings.runtime_bundle_dir,default_bundle_digest=settings.runtime_bundle_digest,
        code_bundle_dir=settings.runtime_code_bundle_dir,
        default_code_bundle_digest=settings.runtime_code_bundle_digest,
        staging_root=settings.data_root/"tmp"/"runtime-downloads")
    sandbox=None;started=time.monotonic()
    try:
        sandbox=await backend.create(request(settings,backend,identity));sandbox.thread_id=identity
        sandbox.turn_id=identity;route=backend.runtime_route(sandbox)
        await runtime.inject(sandbox,capability_token="x"*32,gateway_url=route.gateway_url,
            proxy_url=route.proxy_url,harness="codex",model="gpt-5.6",
            runtime_profile_id="primary-full-cpu",skill_ids=[],skill_digests={},
            logical_thread_id=identity,logical_turn_id=identity)
        payload=b"existing-eager-file";digest=hashlib.sha256(payload).hexdigest()
        await runtime.put_project_file(sandbox,"assets/existing.bin",payload,
            "application/octet-stream")
        result=await runtime.configure_projectfs(sandbox,turn_id=identity,generation=1,
            entries=[{"project_file_id":"file","path":"assets/existing.bin",
                "object_ref":"sha256:"+digest,"sha256":digest,"size":len(payload),
                "mime":"application/octet-stream","version":1}],
            cache_max_bytes=64*1024*1024)
        if (result.mounted or not result.failure
                or result.failure.code.value!="projectfs_mount_unavailable"
                or not result.failure.fallback_allowed):
            observed={"mounted":result.mounted,"files":result.files,"bytes":result.bytes,
                "failure":result.failure.to_mapping() if result.failure else None}
            raise AssertionError("pf07_structured_fallback_missing:"+
                json.dumps(observed,ensure_ascii=False,sort_keys=True))
        await runtime.disable_projectfs(sandbox);await runtime.reset_project_files(sandbox)
        await runtime.put_project_file(sandbox,"assets/existing.bin",payload,
            "application/octet-stream")
        manifest=await runtime.project_file_manifest(sandbox)
        actual={row["path"]:(row["size"],row["sha256"]) for row in manifest["items"]}
        if actual!={"assets/existing.bin":(len(payload),digest)}:
            raise AssertionError("pf07_eager_fallback_unusable")
        report={"passed":True,"revision":subprocess.check_output(
            ["git","rev-parse","HEAD"],text=True).strip(),
            "started_at":datetime.now(timezone.utc).isoformat(),"sandbox_id":sandbox.id,
            "failure":result.failure.to_mapping(),"eager_manifest":manifest,
            "elapsed_seconds":round(time.monotonic()-started,3)}
        target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
        print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    finally:
        if sandbox:
            try:await backend.delete(sandbox)
            except Exception:pass
        await backend.aclose()


if __name__=="__main__":asyncio.run(main())
