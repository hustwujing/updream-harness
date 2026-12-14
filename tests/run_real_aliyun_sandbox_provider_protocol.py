#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace
import uuid

import httpx
from dotenv import dotenv_values
from sqlalchemy import update

from sandbox_harness.common.catalog.catalog import HarnessCatalog
from sandbox_harness.common.catalog.profiles import ProfileCatalogPayload
from sandbox_harness.common.configuration.config import (load_settings,sandbox_duration)
from sandbox_harness.common.contracts.domain import (Harness,ThreadCreate,now)
from sandbox_harness.common.contracts.sandbox_contracts import (SandboxCreateRequest, SandboxNotFound, SandboxScope)
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.db.ownership_models import SandboxOwnershipRow
from sandbox_harness.common.execution.turn_broker import Broker
from sandbox_harness.common.sandbox.pool import SandboxPool
from sandbox_harness.common.sandbox.sandbox_factory import (build_profile_resolver, build_sandbox_backend, primary_provider_releases)
from sandbox_harness.common.sandbox.renewal import SandboxRenewal


ROOT=Path(__file__).resolve().parents[1]


def load_platform_settings(path:Path):
    for key,value in dotenv_values(path).items():
        if value is not None:os.environ[key]=value
    settings=load_settings()
    if settings.backend!="aliyun":raise ValueError("aliyun_backend_required")
    return settings


def creation(settings,backend,case_id:str,run_id:str)->SandboxCreateRequest:
    releases=primary_provider_releases(settings,"aliyun")
    resolver=build_profile_resolver(settings,backend,releases)
    release=releases[Harness.CODEX]
    return SandboxCreateRequest(harness=Harness.CODEX,
        profile=resolver.resolve(Harness.CODEX,release.ref,
            profile_id="primary-full-cpu-codex",revision=release.revision),
        environment={},ttl_seconds=min(600,settings.sandbox_timeout_seconds),
        allocation_id=(case_id.lower()+"-"+run_id)[:160])


async def owned_absent(backend,sandbox_id:str)->bool:
    rows=await backend.list_owned(SandboxScope(backend.namespace))
    return all(row.id!=sandbox_id for row in rows)


async def case_repeated_allocation(settings,run_id):
    backend=build_sandbox_backend(settings);sandbox=None
    try:
        request=creation(settings,backend,"AP01",run_id)
        first=await backend.create(request);sandbox=first
        second=await backend.create(request)
        recovered=await backend.get(first.handle)
        if first.id!=second.id or recovered.handle!=first.handle:
            raise AssertionError("allocation_identity_not_stable")
        return {"sandbox_id":first.id,"create_reused":True,"handle":first.handle.to_mapping()}
    finally:
        if sandbox is not None:await backend.delete(sandbox)
        await backend.aclose()


class DropAcceptedCreate:
    def __init__(self,inner):self.inner=inner;self.dropped=False
    def __getattr__(self,name):return getattr(self.inner,name)
    async def create(self,**kwargs):
        value=await self.inner.create(**kwargs)
        if not self.dropped:
            self.dropped=True
            raise TimeoutError("accepted Aliyun create response dropped")
        return value


async def case_lost_create_response(settings,run_id):
    backend=build_sandbox_backend(settings);sandbox=None
    wrapper=DropAcceptedCreate(backend.client);backend.client=wrapper
    try:
        request=creation(settings,backend,"AP02",run_id)
        sandbox=await backend.create(request)
        if not wrapper.dropped or sandbox.handle.allocation_id!=request.allocation_id:
            raise AssertionError("accepted_create_not_reconciled")
        return {"sandbox_id":sandbox.id,"response_dropped":True,
            "revision":sandbox.handle.revision}
    finally:
        if sandbox is not None:await backend.delete(sandbox)
        await backend.aclose()


async def case_external_delete(settings,run_id):
    backend=build_sandbox_backend(settings);sandbox=None
    try:
        sandbox=await backend.create(creation(settings,backend,"AP03",run_id))
        await backend.client.kill(sandbox.id)
        for _ in range(40):
            try:await backend.get(sandbox.handle)
            except SandboxNotFound:break
            await asyncio.sleep(.25)
        else:raise AssertionError("external_delete_did_not_converge")
        await backend.delete(sandbox)
        if not await owned_absent(backend,sandbox.id):raise AssertionError("external_delete_remained")
        value={"sandbox_id":sandbox.id,"external_delete_converged":True};sandbox=None;return value
    finally:
        if sandbox is not None:await backend.delete(sandbox)
        await backend.aclose()


async def case_endpoint_refresh(settings,run_id):
    backend=build_sandbox_backend(settings);sandbox=None
    try:
        sandbox=await backend.create(creation(settings,backend,"AP04",run_id))
        first=await backend.endpoint(sandbox,8080)
        second=await backend.endpoint(sandbox,8080,force_refresh=True)
        async with httpx.AsyncClient(base_url=second.url,headers=dict(second.headers),
                timeout=20,trust_env=False) as client:
            health=await client.get("/health");health.raise_for_status()
        if "e2b-traffic-access-token" not in second.headers:
            raise AssertionError("authenticated_endpoint_header_missing")
        return {"sandbox_id":sandbox.id,"endpoint_refreshed":first is not second,
            "runtime_health":health.json().get("status")}
    finally:
        if sandbox is not None:await backend.delete(sandbox)
        await backend.aclose()


async def case_repeated_delete(settings,run_id):
    backend=build_sandbox_backend(settings);sandbox=None
    try:
        sandbox=await backend.create(creation(settings,backend,"AP05",run_id))
        identity=sandbox.id
        await backend.delete(sandbox);await backend.delete(sandbox);sandbox=None
        if not await owned_absent(backend,identity):raise AssertionError("repeated_delete_remained")
        return {"sandbox_id":identity,"delete_calls":2,"remaining":0}
    finally:
        if sandbox is not None:await backend.delete(sandbox)
        await backend.aclose()


async def case_configured_ttl_renewal(settings,run_id):
    backend=build_sandbox_backend(settings);sandbox=None
    try:
        request=replace(creation(settings,backend,"AP06",run_id),
            ttl_seconds=min(120,max(30,settings.sandbox_timeout_seconds//4)))
        sandbox=await backend.create(request)
        before=sandbox.expires_at
        policy=SandboxRenewal(settings,"aliyun")
        if not await policy.check(backend,sandbox,force_check=True):
            raise AssertionError("short_sandbox_ttl_did_not_trigger_renewal")
        refreshed=None
        for _ in range(6):
            refreshed=await backend.get(sandbox.handle)
            if before is not None and refreshed.expires_at is not None and refreshed.expires_at>before:
                break
            await asyncio.sleep(.5)
        else:raise AssertionError("provider_ttl_was_not_extended")
        return {"sandbox_id":sandbox.id,"configured_threshold_seconds":policy.threshold,
            "provider_ttl_extended":True}
    finally:
        if sandbox is not None:await backend.delete(sandbox)
        await backend.aclose()


@asynccontextmanager
async def retained_probe(settings,case_id,run_id):
    namespace=f"ali-renew-{case_id.lower()}-{run_id}"
    scoped=settings.model_copy(update={"namespace":namespace})
    backend=build_sandbox_backend(scoped)
    database=ROOT/".data"/"tmp"/f"ali-renew-{case_id.lower()}-{run_id}.db"
    database.parent.mkdir(parents=True,exist_ok=True)
    core=CoreRepository("sqlite+aiosqlite:///"+str(database),namespace=namespace)
    await core.initialize()
    releases=primary_provider_releases(scoped,"aliyun")
    resolver=build_profile_resolver(scoped,backend,releases)
    pool=SandboxPool(backend,{item:releases[item].ref for item in Harness},
        {item:0 for item in Harness},max_sandboxes=2,profile_resolver=resolver,
        ttl_seconds=min(600,scoped.sandbox_timeout_seconds),ownership=core.ownership,
        renew_before_expiry_seconds=sandbox_duration(scoped,"aliyun",
            "sandbox_renew_before_expiry_seconds"))
    catalog=HarnessCatalog()
    profile=catalog.resolve("codex","gpt-5.6","standard")
    thread=await core.create_thread(ThreadCreate(harness=Harness.CODEX,
        model=profile.model,title=case_id),profile,"owner")
    try:
        yield scoped,backend,core,pool,thread
    finally:
        try:
            await pool.close()
            for sandbox in await backend.list_owned(SandboxScope(namespace)):
                await backend.delete(sandbox)
        finally:
            await core.close()
            await backend.aclose()


async def expire_retention(core,identity):
    async with core.transaction() as db:
        await db.execute(update(SandboxOwnershipRow).where(
            SandboxOwnershipRow.id==identity).values(retained_until=now()-timedelta(seconds=1)))


async def case_rebind_wins_cleanup(settings,run_id):
    async with retained_probe(settings,"AP07",run_id) as (_,backend,core,pool,thread):
        sandbox=await pool.acquire(thread_id=thread.id,turn_id="first",harness=Harness.CODEX,
            environment={},ownership_owner_id="owner")
        identity=core.ownership.identity(sandbox.handle.provider,sandbox.handle.allocation_id)
        await pool.release(sandbox,keep_attached=True,keepalive_seconds=60)
        await expire_retention(core,identity)
        sandbox.expires_at=now()+timedelta(seconds=1)
        entered=asyncio.Event();proceed=asyncio.Event();original=backend.renew
        async def delayed(value,*,force=False):
            entered.set()
            await proceed.wait()
            return await original(value,force=force)
        backend.renew=delayed
        acquiring=asyncio.create_task(pool.acquire(thread_id=thread.id,turn_id="second",
            harness=Harness.CODEX,environment={},ownership_owner_id="owner"))
        try:
            await asyncio.wait_for(entered.wait(),30)
            if (await core.ownership.get(identity))["state"]!="LIVE":
                raise AssertionError("rebind_did_not_claim_live_ownership")
            if await core.ownership.claim_retained_cleanup("late-cleaner"):
                raise AssertionError("cleanup_claimed_live_sandbox")
            proceed.set()
            rebound=await asyncio.wait_for(acquiring,60)
            if rebound.id!=sandbox.id or (await backend.get(rebound.handle)).id!=sandbox.id:
                raise AssertionError("rebind_lost_provider_sandbox")
            await pool.release(rebound,keep_attached=False)
            if not await owned_absent(backend,sandbox.id):
                raise AssertionError("rebound_sandbox_cleanup_failed")
            return {"sandbox_id":sandbox.id,"rebind_won":True,"cleanup_claims":0}
        finally:
            proceed.set()
            if not acquiring.done():acquiring.cancel()
            await asyncio.gather(acquiring,return_exceptions=True)
            backend.renew=original


async def case_cleanup_wins_rebind(settings,run_id):
    async with retained_probe(settings,"AP08",run_id) as (scoped,backend,core,pool,thread):
        sandbox=await pool.acquire(thread_id=thread.id,turn_id="first",harness=Harness.CODEX,
            environment={},ownership_owner_id="owner")
        identity=core.ownership.identity(sandbox.handle.provider,sandbox.handle.allocation_id)
        await pool.release(sandbox,keep_attached=True,keepalive_seconds=60)
        await expire_retention(core,identity)
        claim=(await core.ownership.claim_retained_cleanup("cleaner"))[0]
        if (await core.ownership.get(identity))["state"]!="DELETE_PENDING":
            raise AssertionError("cleanup_not_persisted_before_delete")
        broker=object.__new__(Broker)
        broker.settings=scoped;broker.pool=pool;broker.store=core
        phases=[]
        async def phase(_,value):phases.append(value)
        broker._environment_phase=phase
        turn=SimpleNamespace(id="probe-turn",harness=Harness.CODEX,
            runtime_image_digest=pool.images[Harness.CODEX])
        acquiring=asyncio.create_task(broker._acquire_for_turn(thread,turn,None))
        try:
            for _ in range(100):
                if "retiring_sandbox" in phases:break
                await asyncio.sleep(.05)
            else:raise AssertionError("turn_did_not_wait_for_cleanup")
            await backend.delete(sandbox)
            await core.ownership.confirm_absent(identity,"cleaner",claim["claim_generation"])
            await pool.forget_absent_allocation(sandbox.handle.provider,sandbox.handle.allocation_id)
            await core.ownership.confirm_capacity_released(identity,"cleaner",claim["claim_generation"])
            replacement=await asyncio.wait_for(acquiring,90)
            if replacement.id==sandbox.id or phases!=["retiring_sandbox","allocating_sandbox"]:
                raise AssertionError("turn_did_not_resume_with_fresh_sandbox")
            await pool.release(replacement,keep_attached=False)
            if (not await owned_absent(backend,sandbox.id)
                    or not await owned_absent(backend,replacement.id)):
                raise AssertionError("cleanup_winner_left_provider_sandbox")
            return {"old_sandbox_id":sandbox.id,"replacement_sandbox_id":replacement.id,
                "waited_for_cleanup":True}
        finally:
            if not acquiring.done():acquiring.cancel()
            await asyncio.gather(acquiring,return_exceptions=True)


async def case_expired_cleanup_lease_cannot_rebind(settings,run_id):
    async with retained_probe(settings,"AP09",run_id) as (_,backend,core,pool,thread):
        sandbox=await pool.acquire(thread_id=thread.id,turn_id="first",harness=Harness.CODEX,
            environment={},ownership_owner_id="owner")
        identity=core.ownership.identity(sandbox.handle.provider,sandbox.handle.allocation_id)
        await pool.release(sandbox,keep_attached=True,keepalive_seconds=60)
        await expire_retention(core,identity)
        claim=(await core.ownership.claim_retained_cleanup("first-cleaner"))[0]
        entered=asyncio.Event();proceed=asyncio.Event();original=backend.delete
        async def delayed(value):
            entered.set()
            await proceed.wait()
            return await original(value)
        backend.delete=delayed
        deleting=asyncio.create_task(backend.delete(sandbox))
        try:
            await asyncio.wait_for(entered.wait(),30)
            async with core.transaction() as db:
                await db.execute(update(SandboxOwnershipRow).where(
                    SandboxOwnershipRow.id==identity).values(
                    claim_expires_at=now()-timedelta(seconds=1)))
            try:
                await pool.acquire(thread_id=thread.id,turn_id="second",harness=Harness.CODEX,
                    environment={},ownership_owner_id="owner")
            except ValueError as exc:
                if str(exc)!="sandbox_ownership_binding_conflict":raise
            else:raise AssertionError("expired_cleanup_lease_rebound_deleting_sandbox")
            proceed.set()
            await asyncio.wait_for(deleting,60)
            try:
                await core.ownership.confirm_absent(identity,"first-cleaner",claim["claim_generation"])
            except RuntimeError as exc:
                if str(exc)!="stale_sandbox_cleanup_claim":raise
            else:raise AssertionError("stale_cleanup_owner_committed_absence")
            successor=(await core.ownership.claim_retained_cleanup("second-cleaner"))[0]
            await core.ownership.confirm_absent(identity,"second-cleaner",successor["claim_generation"])
            await pool.forget_absent_allocation(sandbox.handle.provider,sandbox.handle.allocation_id)
            await core.ownership.confirm_capacity_released(identity,"second-cleaner",
                successor["claim_generation"])
            fresh=await pool.acquire(thread_id=thread.id,turn_id="third",harness=Harness.CODEX,
                environment={},ownership_owner_id="owner")
            if fresh.id==sandbox.id:raise AssertionError("fresh_turn_reused_deleted_sandbox")
            await pool.release(fresh,keep_attached=False)
            if (not await owned_absent(backend,sandbox.id)
                    or not await owned_absent(backend,fresh.id)):
                raise AssertionError("expired_lease_case_left_provider_sandbox")
            return {"old_sandbox_id":sandbox.id,"fresh_sandbox_id":fresh.id,
                "stale_cleanup_fenced":True}
        finally:
            proceed.set()
            if not deleting.done():deleting.cancel()
            await asyncio.gather(deleting,return_exceptions=True)
            backend.delete=original


async def case_template_matrix(settings,run_id):
    raw=settings.profile_catalog_path.read_text()
    payload=ProfileCatalogPayload.model_validate_json(raw)
    backend=build_sandbox_backend(settings);created=[];results=[]
    primary=primary_provider_releases(settings,"aliyun")
    resolver=build_profile_resolver(settings,backend,primary)
    try:
        for runtime_profile in payload.runtime_dependency_profiles:
            releases=runtime_profile.provider_releases.get("aliyun",{})
            if set(releases)!=set(runtime_profile.supported_harnesses):
                raise AssertionError("aliyun_template_matrix_incomplete:"+runtime_profile.id)
            for harness_name in runtime_profile.supported_harnesses:
                harness=Harness(harness_name);release=releases[harness_name]
                request=SandboxCreateRequest(harness=harness,profile=resolver.resolve(
                    harness,release.ref,profile_id=runtime_profile.id,
                    revision=release.revision),environment={},ttl_seconds=min(
                    600,settings.sandbox_timeout_seconds),allocation_id=(
                    f"ap10-{runtime_profile.id}-{harness_name}-{run_id}")[:160])
                sandbox=await backend.create(request);created.append(sandbox)
                endpoint=await backend.endpoint(sandbox,8080)
                async with httpx.AsyncClient(base_url=endpoint.url,
                        headers=dict(endpoint.headers),timeout=30,trust_env=False) as client:
                    response=await client.get("/health");response.raise_for_status()
                health=response.json()
                if (sandbox.profile.provider_ref!=release.ref
                        or sandbox.handle.revision!=release.revision
                        or health.get("status") not in {"ok","bootstrap"}):
                    raise AssertionError("aliyun_template_identity_mismatch:"+json.dumps({
                        "expected_ref":release.ref,"actual_ref":sandbox.profile.provider_ref,
                        "expected_revision":release.revision,
                        "actual_revision":sandbox.handle.revision,
                        "health":health.get("status")},sort_keys=True))
                await backend.delete(sandbox);created.remove(sandbox)
                if not await owned_absent(backend,sandbox.id):
                    raise AssertionError("aliyun_template_delete_not_converged")
                results.append({"profile":runtime_profile.id,"harness":harness_name,
                    "template_id":release.ref,"revision":release.revision,
                    "runtime_health":health.get("status")})
        return {"templates":results,"count":len(results),"all_deleted":True}
    finally:
        for sandbox in reversed(created):
            await backend.delete(sandbox)
        await backend.aclose()


CASES={"AP01":case_repeated_allocation,"AP02":case_lost_create_response,
    "AP03":case_external_delete,"AP04":case_endpoint_refresh,"AP05":case_repeated_delete,
    "AP06":case_configured_ttl_renewal,"AP07":case_rebind_wins_cleanup,
    "AP08":case_cleanup_wins_rebind,"AP09":case_expired_cleanup_lease_cannot_rebind,
    "AP10":case_template_matrix}


async def run(args)->dict:
    settings=load_platform_settings(Path(args.env_file));selected=[x for x in args.cases.split(",") if x]
    unknown=set(selected)-set(CASES)
    if unknown:raise ValueError("unknown_aliyun_provider_cases:"+",".join(sorted(unknown)))
    revision=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    worktree_dirty=bool(subprocess.check_output(["git","status","--porcelain"],
        cwd=ROOT,text=True).strip())
    run_id=uuid.uuid4().hex[:20];results={};passed=True
    for identity in selected:
        started=time.monotonic()
        try:evidence=await CASES[identity](settings,run_id)
        except Exception as exc:
            passed=False;evidence={"error":type(exc).__name__,"detail":str(exc)}
        results[identity]={"passed":"error" not in evidence,
            "elapsed_seconds":round(time.monotonic()-started,3),"evidence":evidence}
    return {"schema_version":1,"run_id":run_id,"revision":revision,
        "worktree_dirty":worktree_dirty,"provider":"aliyun",
        "timestamp":datetime.now(timezone.utc).isoformat(),"passed":passed,"cases":results}


def main()->None:
    parser=argparse.ArgumentParser();parser.add_argument("--cases",default=",".join(CASES))
    parser.add_argument("--env-file",default=str(ROOT/".data/config/platform.env"))
    parser.add_argument("--report",default=str(
        ROOT/".data/evidence/sandbox-provider/aliyun-latest.json"));args=parser.parse_args()
    report=asyncio.run(run(args));target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(report,ensure_ascii=False));raise SystemExit(0 if report["passed"] else 1)


if __name__=="__main__":main()
