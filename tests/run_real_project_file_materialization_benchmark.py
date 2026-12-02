#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import subprocess
import time
import uuid

import httpx

from run_real_parallel_protocol import load_platform_settings
from sandbox_harness.common.contracts.domain import Harness
from sandbox_harness.common.contracts.sandbox_contracts import SandboxCreateRequest,SandboxScope
from sandbox_harness.common.execution.turn_broker import Broker
from sandbox_harness.common.sandbox.runtime import RuntimeClient
from sandbox_harness.common.sandbox.sandbox_factory import (
    build_profile_resolver,build_sandbox_backend,primary_provider_releases)
from sandbox_harness.common.storage.objects import object_store


ROOT=Path(__file__).resolve().parents[1]


def benchmark_namespace(identity:str)->str:
    return 'pfbench-'+hashlib.sha256(identity.encode()).hexdigest()[:20]


def request(settings,backend,identity):
    releases=primary_provider_releases(settings,"aliyun");release=releases[Harness.CODEX]
    profile=build_profile_resolver(settings,backend,releases).resolve(
        Harness.CODEX,release.ref,profile_id="primary-full-cpu-codex",
        revision=release.revision)
    return SandboxCreateRequest(harness=Harness.CODEX,profile=profile,environment={},
        ttl_seconds=min(900,settings.sandbox_timeout_seconds),allocation_id=identity)


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--files",type=int,default=8)
    parser.add_argument("--mib",type=int,default=16)
    parser.add_argument("--concurrency",type=int,default=2)
    parser.add_argument("--report",default=".data/evidence/project-file-materialization-real.json")
    args=parser.parse_args()
    if not 2<=args.files<=16 or not 4<=args.mib<=64 or not 2<=args.concurrency<=4:
        raise ValueError("benchmark_shape_invalid")
    settings=load_platform_settings()
    if settings.backend!="aliyun":raise ValueError("aliyun_backend_required")
    identity="pfbench-"+uuid.uuid4().hex
    settings=settings.model_copy(update={"namespace":benchmark_namespace(identity)})
    backend=build_sandbox_backend(settings)
    objects=object_store(settings);runtime=RuntimeClient(
        timeout_seconds=settings.sandbox_timeout_seconds,
        request_retry_attempts=settings.runtime_request_retry_attempts,
        request_retry_initial_delay_seconds=settings.runtime_request_retry_initial_delay_seconds,
        request_retry_backoff_multiplier=settings.runtime_request_retry_backoff_multiplier,
        request_retry_max_delay_seconds=settings.runtime_request_retry_max_delay_seconds,
        checkpoint_upload_concurrency=settings.runtime_checkpoint_upload_concurrency,
        bundle_dir=settings.runtime_bundle_dir,default_bundle_digest=settings.runtime_bundle_digest,
        code_bundle_dir=settings.runtime_code_bundle_dir,
        default_code_bundle_digest=settings.runtime_code_bundle_digest,
        staging_root=settings.data_root/"tmp"/"runtime-downloads",backend=backend)
    sandbox=None;references=[];files=[];results=[];profiles=[];started=time.monotonic()
    active={'mode':'setup','file_index':-1,'path':''}
    try:
        size=args.mib*1024*1024
        for index in range(args.files):
            block=hashlib.sha256(f"{identity}:{index}".encode()).digest()
            data=(block*(size//len(block)+1))[:size]
            reference,digest=await asyncio.to_thread(objects.put,data);references.append(reference)
            files.append(SimpleNamespace(id=f"bench-{index}",path=f"assets/bench-{index}.bin",
                object_ref=reference,sha256=digest,size=size,mime="application/octet-stream"))
        sandbox=await backend.create(request(settings,backend,identity))
        sandbox.thread_id=identity;sandbox.turn_id=identity;route=backend.runtime_route(sandbox)
        await runtime.inject(sandbox,capability_token="benchmark-no-provider-access",
            gateway_url=route.gateway_url,proxy_url=route.proxy_url,harness="codex",model="gpt-5.6",
            runtime_profile_id="primary-full-cpu",skill_ids=[],skill_digests={},
            logical_thread_id=identity,logical_turn_id=identity)

        async def old_serial():
            for index,value in enumerate(files):
                active.update(mode='serial',file_index=index,path=value.path)
                data=await asyncio.to_thread(objects.get,value.object_ref,
                    maximum=settings.max_artifact_bytes)
                if len(data)!=value.size or hashlib.sha256(data).hexdigest()!=value.sha256:
                    raise AssertionError("serial_object_identity_mismatch")
                await runtime.put_project_file(sandbox,value.path,data,value.mime)

        async def profile(label):
            overview=await runtime.inspect_overview(sandbox)
            processes=await runtime.inspect_processes(sandbox)
            memory=[int(row.get('memory_bytes') or 0) for row in processes.get('items',[])]
            profiles.append({'label':label,'workspace_bytes':int(overview.get('disk_used') or 0),
                'process_rss_bytes':sum(memory),'largest_process_rss_bytes':max(memory,default=0)})

        async def new_parallel():
            broker=object.__new__(Broker);broker.objects=objects;broker.runtime=runtime
            broker.settings=settings.model_copy(update={
                "runtime_project_file_concurrency":args.concurrency})
            await broker._materialize_project_files(sandbox,files)

        expected={value.path:(value.size,value.sha256) for value in files}
        async def run(label,operation):
            active.update(mode=label,file_index=-1,path='')
            await runtime.reset_project_files(sandbox);await profile(label+'-before')
            begin=time.monotonic();await operation();await profile(label+'-after')
            elapsed=time.monotonic()-begin;manifest=await runtime.project_file_manifest(sandbox)
            actual={row["path"]:(row["size"],row["sha256"]) for row in manifest["items"]}
            if actual!=expected:raise AssertionError(label+"_manifest_mismatch")
            results.append({"mode":label,"seconds":round(elapsed,3),"files":len(files),
                "bytes":sum(value.size for value in files)})

        await run("serial",old_serial)
        await run("parallel",new_parallel)
        await run("parallel",new_parallel)
        await run("serial",old_serial)
        serial=sorted(row["seconds"] for row in results if row["mode"]=="serial")
        parallel=sorted(row["seconds"] for row in results if row["mode"]=="parallel")
        serial_mean=sum(serial)/len(serial);parallel_mean=sum(parallel)/len(parallel)
        report={"passed":parallel_mean<serial_mean,"revision":subprocess.check_output(
            ["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
            "started_at":datetime.now(timezone.utc).isoformat(),"backend":"aliyun",
            "runtime_code_bundle_digest":settings.runtime_code_bundle_digest,
            "parallel_concurrency":args.concurrency,
            "sandbox_id":sandbox.id,"runs":results,"serial_mean_seconds":round(serial_mean,3),
            "parallel_mean_seconds":round(parallel_mean,3),
            "speedup":round(serial_mean/parallel_mean,3),
            "resource_profiles":profiles,
            "total_seconds":round(time.monotonic()-started,3)}
        target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
        print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        if not report["passed"]:raise AssertionError("parallel_materialization_not_faster")
    except BaseException as exc:
        records=[]
        status_code=(exc.response.status_code
            if isinstance(exc,httpx.HTTPStatusError) else None)
        if sandbox is not None:
            try:
                diagnostics=await runtime.diagnostics(sandbox)
                for row in diagnostics.get('records',[]):
                    if row.get('event_name')!='http.request.failed':continue
                    attributes=row.get('attributes') or {}
                    records.append({'event_name':row.get('event_name'),
                        'exception_type':attributes.get('exception.type',''),
                        'exception_stacktrace':attributes.get('exception.stacktrace','')})
            except Exception:
                pass
        failure={'passed':False,'revision':subprocess.check_output(
            ['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
            'failure_type':type(exc).__name__,'runtime_failures':records[-5:],
            'http_status_code':status_code,
            'active_transfer':active,'resource_profiles':profiles,
            'total_seconds':round(time.monotonic()-started,3)}
        target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(failure,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(failure,ensure_ascii=False,indent=2),flush=True)
        raise
    finally:
        if sandbox is not None:await backend.delete(sandbox)
        for reference in references:
            await asyncio.to_thread(objects.delete,reference)
        rows=await backend.list_owned(SandboxScope(settings.namespace))
        if sandbox is not None and any(row.id==sandbox.id for row in rows):
            raise AssertionError("benchmark_sandbox_cleanup_failed")
        await backend.aclose()


if __name__=="__main__":asyncio.run(main())
