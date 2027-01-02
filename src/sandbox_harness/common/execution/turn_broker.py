from __future__ import annotations

from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
from sandbox_harness.common.observability.observability import (observed, event, enrich, carrier, add_link, business_metric, telemetry, failure_origin)
from sandbox_harness.common.observability.http import (observed_async_client)

import asyncio
import hashlib
import json
import logging
import mimetypes
import re
from pathlib import PurePosixPath
from collections import defaultdict,OrderedDict
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
import httpx

from sandbox_harness.common.security.capability import (CapabilityCodec)
from sandbox_harness.common.catalog.catalog import (HarnessCatalog)
from sandbox_harness.common.configuration.config import (
    Settings,load_persistent_workspace_policy,sandbox_duration)
from sandbox_harness.common.contracts.domain import (EventKind, Harness, ItemType, RuntimeResult, TERMINAL, TurnCreate, TurnState, TurnView, now)
from sandbox_harness.common.storage.objects import (ObjectStore, object_chunks)
from sandbox_harness.common.storage.checkpoints import (verify_checkpoint_archive)
from sandbox_harness.common.contracts.errors import TURN_FAILURES, public_failure, verified_model_cause
from sandbox_harness.common.contracts.public_errors import public_error_event
from sandbox_harness.common.contracts.projectfs import (ProjectFSError,
    ProjectFSErrorCode,projectfs_error)
from sandbox_harness.common.sandbox.pool import (SandboxPool)
from sandbox_harness.common.sandbox.renewal import SandboxRenewal
from sandbox_harness.common.sandbox.runtime import (
    RuntimeClient,RuntimeStreamInterrupted,RuntimeTransferError)
from sandbox_harness.common.sandbox.sandbox import (SandboxNotFound)
from sandbox_harness.common.sandbox.sandbox_factory import (SandboxProfileResolver)
from sandbox_harness.common.contracts.sandbox_contracts import (
    SandboxCreateOutcomeUnknown, SandboxHandle, SandboxProviderUnavailable)
from sandbox_harness.common.db.models import utc_datetime
from sandbox_harness.common.events.runtime_stream import RuntimeStreamBuffer
from sandbox_harness.common.sites.site_bundle import (build_site_archive_from_paths, normalize_site_slug)


ROUTES = {
    Harness.CODEX: ["/v1/models/codex", "/v1/providers", "/v1/artifacts", "/v1/media", "/v1/sites", "/v1/job-group-drafts", "/v1/job-groups", "/v1/jobs", "/v1/job-artifacts", "/v1/execution/catalog", "/v1/operations", "/v1/reviews", "/v1/public-http"],
    Harness.CLAUDE: ["/v1/models/claude", "/v1/providers", "/v1/artifacts", "/v1/media", "/v1/sites", "/v1/job-group-drafts", "/v1/job-groups", "/v1/jobs", "/v1/job-artifacts", "/v1/execution/catalog", "/v1/operations", "/v1/reviews", "/v1/public-http"],
    Harness.DEEPSEEK: ["/v1/models/deepseek", "/v1/providers", "/v1/artifacts", "/v1/media", "/v1/sites", "/v1/job-group-drafts", "/v1/job-groups", "/v1/jobs", "/v1/job-artifacts", "/v1/execution/catalog", "/v1/operations", "/v1/reviews", "/v1/public-http"],
}

logger = logging.getLogger(__name__)


class SandboxAllocationTimeout(RuntimeError):
    error_code = "sandbox_allocation_timeout"


class SandboxAllocationReconciliationTimeout(SandboxAllocationTimeout):
    error_code = "sandbox_allocation_reconciliation_timeout"


@dataclass(frozen=True)
class RuntimeDiagnosticState:
    instance_id:str
    cursor:int
    counters:dict[str,int]


def turn_exception_code(exc):
    """Keep explicit outer semantics. Only registered causes may refine wrappers."""
    current=exc
    for _ in range(6):
        code=getattr(current,"error_code",None)
        if (isinstance(code,str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,79}",code)
                and (current is exc or code in TURN_FAILURES)):
            return code
        if isinstance(current,(httpx.ReadError,httpx.ReadTimeout,httpx.RemoteProtocolError)):
            return "runtime_transport_interrupted"
        if current.__cause__ is None:
            break
        current=current.__cause__
    return type(exc).__name__


async def reconcile_native_model_error(store,turn_id:str,error_code:str,error_detail:str)->tuple[str,str]:
    if error_code not in {'model_rate_limited','harness_failed','other','model_request_invalid','model_upstream_rejected'}:return error_code,error_detail
    observed=await store.latest_model_activity_error(turn_id)
    resolved=verified_model_cause(error_code,observed)
    return (resolved,resolved) if resolved!=error_code else (error_code,error_detail)


class CheckpointRestoreError(RuntimeError):
    error_code="checkpoint_restore_failed"


class CheckpointRestoreUnavailable(CheckpointRestoreError):
    error_code="sandbox_workspace_restore_unavailable"


class CheckpointRollbackRequired(CheckpointRestoreError):
    error_code="checkpoint_version_rolled_back"


def checkpoint_restore_error(exc:httpx.HTTPError)->CheckpointRestoreError:
    transient=isinstance(exc,(httpx.TimeoutException,httpx.TransportError))
    if isinstance(exc,httpx.HTTPStatusError):
        transient=exc.response.status_code in {408,429,500,502,503,504}
    if transient:
        return CheckpointRestoreUnavailable(
            "Sandbox connection was unavailable while restoring the saved workspace")
    return CheckpointRestoreError("Runtime rejected the saved workspace checkpoint")


class Broker:
    def __init__(self, settings: Settings, store, objects: ObjectStore, pool: SandboxPool,
                 runtime: RuntimeClient, catalog: HarnessCatalog, *, execution_enabled: bool = True):
        self.reference_switch = ReferenceSwitch()
        self.settings = settings
        self.store = store
        self.objects = objects
        self.pool = pool
        self.runtime = runtime
        self.codec = CapabilityCodec.from_settings(settings)
        self.catalog = catalog
        self.execution_enabled = execution_enabled
        self.admits_ready_turns = callable(getattr(store, "claim_ready_turn", None))
        self.admission_lock = asyncio.Lock()
        selected_policy=load_persistent_workspace_policy(settings)
        self.workspace_policy=(selected_policy if selected_policy
            and settings.backend in selected_policy.sandbox_providers else None)
        self.tasks: dict[str, asyncio.Task] = {}
        self._pending_sandbox_acquisitions: dict[str, asyncio.Future[None]] = {}
        self.reconciliation_tasks: dict[str, asyncio.Task] = {}
        self.locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.lock_users: dict[str, int] = defaultdict(int)
        self.lock_guard = asyncio.Lock()
        self.input_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.input_lock_users: dict[str, int] = defaultdict(int)
        self.input_lock_guard = asyncio.Lock()
        self.active_sandboxes = {}
        self.input_wakes: dict[str, asyncio.Event] = {}
        self.continuation_ready=asyncio.Event()
        self._runtime_diagnostics:OrderedDict[str,RuntimeDiagnosticState]=OrderedDict()
        self.instance_id = "broker-" + __import__("uuid").uuid4().hex
        self.leases: dict[str, int] = {}
        self.heartbeats: dict[str, asyncio.Task] = {}
        self._provider_renew_locks: dict[str, asyncio.Lock] = {}
        self._provider_renew_stopped: set[str] = set()
        self.cancellation_handlers: set[str] = set()
        self.recovery_task: asyncio.Task | None = None
        self.ready_task: asyncio.Task | None = None
        self.reaper_task: asyncio.Task | None = None
        self.closing = False

    async def _workspace_mount(self,owner_id:str,*,include_degraded:bool=False):
        if not self.workspace_policy:return None
        try:return await self.store.persistent_workspace_mount(owner_id,self.workspace_policy,
            include_degraded=include_degraded)
        except Exception as exc:
            event('persistent_workspace.mount_lookup_failed',level=logging.WARNING,
                provider=self.workspace_policy.provider,exc=exc)
            return None

    @staticmethod
    def _sandbox_workspace(sandbox,mount):
        return (mount if mount and sandbox.metadata.get(
            'sandbox-harness.io/workspace-binding')==mount.binding_id else None)

    def _sandbox_profile_for_turn(self,turn:TurnView):
        current=self.pool.profile_resolver
        handle=self._turn_handle(turn)
        resolver=SandboxProfileResolver(provider=self.pool.backend.provider,
            runtime_contract=current.runtime_contract,
            runtime_bundle_digest=turn.runtime_bundle_digest or current.runtime_bundle_digest,
            runtime_code_bundle_digest=(turn.runtime_code_bundle_digest
                or current.runtime_code_bundle_digest))
        return resolver.resolve(turn.harness,
            turn.runtime_image_digest or self.settings.image_for(turn.harness.value),
            revision=handle.revision)

    @asynccontextmanager
    async def thread_lock(self, thread_id: str):
        async with self.lock_guard:
            lock = self.locks[thread_id]
            self.lock_users[thread_id] += 1
        try:
            async with lock:
                yield
        finally:
            async with self.lock_guard:
                self.lock_users[thread_id] -= 1
                if self.lock_users[thread_id] == 0:
                    self.lock_users.pop(thread_id, None)
                    self.locks.pop(thread_id, None)

    @asynccontextmanager
    async def input_lock(self, turn_id: str):
        async with self.input_lock_guard:
            lock = self.input_locks[turn_id]
            self.input_lock_users[turn_id] += 1
        try:
            async with lock:
                yield
        finally:
            async with self.input_lock_guard:
                self.input_lock_users[turn_id] -= 1
                if self.input_lock_users[turn_id] == 0:
                    self.input_lock_users.pop(turn_id, None)
                    self.input_locks.pop(turn_id, None)

    def _schedule(self, turn_id: str) -> None:
        if self.closing or not self.execution_enabled:return
        task = self.tasks.get(turn_id)
        if task and not task.done():
            return
        self.tasks[turn_id] = asyncio.create_task(self._process(turn_id), name="turn-" + turn_id)

    async def _dispatch_ready_turns(self) -> None:
        if not self.execution_enabled or self.closing:
            return
        async with self.admission_lock:
            sandbox_limit = (self.pool.max_sandboxes - sum(self.pool.targets.values())
                             if self.pool.ownership else 0)

            async def claim_and_schedule():
                turn = await self.store.claim_ready_turn(self.instance_id, self.settings.turn_lease_seconds,
                    owner_limit=self.settings.turn_owner_concurrency,
                    global_limit=self.settings.turn_global_concurrency,
                    priority_levels=self.settings.turn_priority_levels,
                    max_wait_seconds=self.settings.turn_priority_max_wait_seconds,
                    sandbox_limit=sandbox_limit)
                if turn:
                    self.leases[turn.id] = turn.recovery_generation
                    if self.closing:
                        await self._release_turn_lease_safely(turn.id, turn.recovery_generation)
                    else:
                        self._schedule(turn.id)
                return turn

            for _ in range(self.settings.turn_global_concurrency):
                if self.closing or not await self._database_call(claim_and_schedule()):
                    break

    async def _advance_thread_queue(self, thread_id: str, completed_turn_id: str) -> None:
        next_turn = await self.store.claim_next_turn(thread_id, completed_turn_id)
        if self.admits_ready_turns:
            if self.store.events:
                await self.store.events.publish_turn_ready(next_turn.id if next_turn else completed_turn_id)
            await self._dispatch_ready_turns()
        elif next_turn:
            self._schedule(next_turn.id)

    def status(self) -> dict:
        return {
            "instance_id": self.instance_id,
            "execution_enabled": self.execution_enabled,
            "active_turns": len([task for task in self.tasks.values() if not task.done()]),
            "active_reconciliations": len([task for task in self.reconciliation_tasks.values()
                if not task.done()]),
            "owned_leases": len(self.leases),
            "recovery_scanner": bool(self.recovery_task and not self.recovery_task.done()),
            "orphan_reaper": bool(self.reaper_task and not self.reaper_task.done()),
        }

    async def start(self, *, start_reaper: bool = True) -> None:
        if not self.execution_enabled:
            raise RuntimeError("request_only_broker_cannot_start")
        validate=getattr(self.pool.backend,"validate_active_providers",None)
        if validate:validate(await self.store.active_sandbox_providers())
        ready_cursor=(await self.store.events.latest_turn_ready_id()
            if self.store.events else "0-0")
        await self.reconcile()
        await self.deliver_pending_interaction_responses()
        if start_reaper:
            try:
                await self.cleanup_startup_orphans()
            except Exception:
                logger.exception("Startup orphan reconciliation failed")
        self.recovery_task = asyncio.create_task(self._recovery_loop(), name="turn-recovery-loop")
        if self.store.events:
            self.ready_task=asyncio.create_task(self._ready_loop(ready_cursor),
                name="turn-ready-loop")
        if start_reaper:
            self.reaper_task = asyncio.create_task(self._reaper_loop(), name="sandbox-orphan-reaper")

    async def cleanup_startup_orphans(self) -> None:
        await self.pool.retry_deletions()
        # A peer may create an object concurrently. Its durable allocation intent
        # precedes visibility, so take the ownership snapshot after inventory.
        inventory=await self.pool.list_owned()
        active_keys=({self.pool.sandbox_key(sandbox) for sandbox in self.active_sandboxes.values()}
            | await self.pool.managed_sandbox_keys() | await self.store.active_sandbox_keys())
        allocations=getattr(self.store,'active_sandbox_allocations',None)
        active_allocations=await allocations() if allocations else set()
        for sandbox in inventory:
            allocation=(sandbox.handle.provider,sandbox.handle.allocation_id)
            if self.pool.sandbox_key(sandbox) not in active_keys and allocation not in active_allocations:
                event("sandbox.orphan.delete",level=logging.WARNING,sandbox_id=sandbox.id)
                await self.pool.backend.delete(sandbox)

    async def _turn_inventory(self,turn)->list:
        if not turn.sandbox_id:return []
        handle=self._turn_handle(turn)
        try:return [await self.pool.backend.get(handle)]
        except SandboxNotFound:return []

    @staticmethod
    def _turn_handle(turn)->SandboxHandle:
        if not turn.sandbox_handle_json:
            raise RuntimeError("nonterminal_turn_sandbox_handle_missing")
        try:return SandboxHandle.from_mapping(json.loads(turn.sandbox_handle_json))
        except (TypeError,ValueError) as exc:
            raise RuntimeError("nonterminal_turn_sandbox_handle_invalid") from exc

    @staticmethod
    def _handle_json(sandbox)->str:
        if sandbox.handle is None:raise RuntimeError("allocated_sandbox_handle_missing")
        return json.dumps(sandbox.handle.to_mapping(),sort_keys=True,separators=(",",":"))

    def _revoke_headers(self, turn, sandbox_id="") -> dict:
        return {**carrier(),"X-Sandbox-Harness-Control":self.settings.gateway_control_key,
            "X-Updream-Turn-ID":turn.id,"X-Updream-Thread-ID":turn.thread_id,
            "X-Updream-Sandbox-ID":sandbox_id or turn.sandbox_id}

    async def close(self, *, sandbox_acquire_grace_seconds: float = 0) -> set[tuple[str,str]]:
        self.closing = True
        if self.recovery_task:
            self.recovery_task.cancel()
        if self.ready_task:
            self.ready_task.cancel()
        if self.reaper_task:
            self.reaper_task.cancel()
        pending = [future for future in self._pending_sandbox_acquisitions.values()
            if not future.done()]
        if pending and sandbox_acquire_grace_seconds > 0:
            event("sandbox.acquire.shutdown_drain", count=len(pending))
            _, unfinished = await asyncio.wait(pending, timeout=sandbox_acquire_grace_seconds)
            if unfinished:
                event("sandbox.acquire.shutdown_drain_timeout", level=logging.WARNING,
                    count=len(unfinished))
        preserve_sandbox_keys={self.pool.sandbox_key(sandbox)
            for sandbox in self.active_sandboxes.values()}
        for turn_id,task in list(self.tasks.items()):
            # A pause is already represented by task cancellation. Cancelling it a
            # second time interrupts the checkpoint transaction during shutdown.
            if not task.cancelling() and turn_id not in self.cancellation_handlers:
                task.cancel()
        for task in list(self.reconciliation_tasks.values()):
            if not task.cancelling():task.cancel()
        values = ([task for task in (self.recovery_task,self.ready_task,self.reaper_task) if task]
            + list(self.tasks.values()) + list(self.reconciliation_tasks.values()))
        if values:
            await asyncio.gather(*values, return_exceptions=True)
        heartbeats=list(self.heartbeats.values())
        for heartbeat in heartbeats:heartbeat.cancel()
        if heartbeats:await asyncio.gather(*heartbeats,return_exceptions=True)
        self.heartbeats.clear()
        for turn_id, generation in list(self.leases.items()):
            await self._release_turn_lease_safely(turn_id,generation)
        return preserve_sandbox_keys

    async def _recovery_loop(self) -> None:
        while True:
            await asyncio.sleep(self.settings.recovery_scan_seconds)
            for wake in tuple(self.input_wakes.values()):
                wake.set()
            try:
                await self.reconcile()
                await self.deliver_pending_interaction_responses()
            except Exception:
                logger.exception("Expired Turn reconciliation failed")

    async def _ready_loop(self,cursor:str)->None:
        while True:
            cursor,turn_ids=await self.store.events.wait_turn_ready(cursor)
            if turn_ids:
                self.continuation_ready.set()
            for turn_id in turn_ids:
                wake=self.input_wakes.get(turn_id)
                if wake:
                    wake.set()
            if self.admits_ready_turns:
                if turn_ids:
                    try:
                        await self._dispatch_ready_turns()
                    except Exception:
                        logger.exception("Ready Turn dispatch failed")
                continue
            for turn_id in dict.fromkeys(turn_ids):
                if turn_id not in self.tasks and turn_id not in self.reconciliation_tasks:
                    self._schedule(turn_id)

    async def _reaper_loop(self) -> None:
        while True:
            await asyncio.sleep(self.settings.orphan_reaper_seconds)
            try:
                await self.cleanup_startup_orphans()
            except Exception:
                logger.exception("Periodic orphan reconciliation failed")

    async def reconcile(self) -> None:
        pending=[]
        recoverable = (await self.store.recoverable_turns(only_admitted=True)
                       if self.admits_ready_turns else await self.store.recoverable_turns())
        for turn in recoverable:
            if turn.id in self.tasks or turn.id in self.reconciliation_tasks:
                continue
            async def run(value=turn):
                try:
                    await self._reconcile_turn(value)
                except asyncio.CancelledError:
                    generation=self.leases.get(value.id)
                    if (generation is not None and await self.store.owns_turn_lease(
                            value.id,self.instance_id,generation)):
                        await asyncio.shield(self.store.release_turn_lease(
                            value.id,self.instance_id,generation))
                    self.leases.pop(value.id,None)
                    event("turn.reconciliation.cancelled",level=logging.WARNING,
                        turn_id=value.id)
                except Exception:
                    logger.exception("Turn reconciliation failed turn=%s", value.id)
                    generation = self.leases.pop(value.id, None)
                    if generation is not None:
                        await self._release_turn_lease_safely(value.id,generation)
                finally:
                    self.reconciliation_tasks.pop(value.id,None)
            task=asyncio.create_task(run(),name="turn-reconcile-"+turn.id)
            self.reconciliation_tasks[turn.id]=task
            pending.append(task)
        if pending:
            await asyncio.gather(*pending,return_exceptions=True)
        if self.admits_ready_turns:
            await self._dispatch_ready_turns()

    @observed("turn.recover", new_trace=True)
    async def _reconcile_turn(self, turn) -> None:
        if self.closing or turn.id in self.tasks:
            return
        claimed = await self._claim_turn_safely(turn.id)
        if not claimed:
            return
        self.leases[turn.id] = claimed.recovery_generation
        heartbeat = asyncio.create_task(self._heartbeat(turn.id, claimed.recovery_generation))
        try:
            if claimed.cancel_requested and claimed.state != TurnState.CLEANING:
                self._schedule(turn.id); return
            control = await self.store.get_thread_control(turn.thread_id)
            participant = (await self.store.get_pause_participant(turn.thread_id,
                "primary_harness", turn.id, control.generation)
                if control.state.value == "PAUSING" else None)
            if participant and participant.state.value == "REQUESTED":
                self._schedule(turn.id); return
            if claimed.state == TurnState.QUEUED:
                self._schedule(turn.id); return
            if claimed.state == TurnState.CLEANING and claimed.pending_final_state:
                if not claimed.sandbox_id and not claimed.runtime_execution_id and self.pool.ownership:
                    thread = await self.store.get_thread(claimed.thread_id)
                    await self.pool.ownership.abandon_unstarted_binding(thread.owner_id, thread.id,
                        claimed.id, self.instance_id, claimed.recovery_generation)
                if claimed.capability_nonce:
                    try:
                        async with observed_async_client('sandbox-gateway',timeout=5, trust_env=False) as client:
                            response = await client.post(self.settings.gateway_url.rstrip('/') + '/internal/revoke/' + claimed.capability_nonce,
                                headers=self._revoke_headers(claimed))
                            response.raise_for_status()
                    except Exception as exc:
                        await self.store.append_event(turn.id, EventKind.WARNING, {
                            "code": "recovery_capability_revoke_failed", "detail": type(exc).__name__})
                for sandbox in await self._turn_inventory(claimed):
                    await self.pool.retire(sandbox,turn_lease=(turn.id,self.instance_id,
                        claimed.recovery_generation))
                target = TurnState(claimed.pending_final_state)
                await self.store.append_event(turn.id, EventKind.WARNING, {"code": "turn_cleanup_recovered",
                    "generation": claimed.recovery_generation, "final_state": target.value})
                logger.warning("Recovered cleanup turn=%s generation=%s final=%s", turn.id, claimed.recovery_generation, target.value)
                if target == TurnState.FAILED:
                    errors=[item for item in await self.store.items_after(turn.thread_id)
                        if item.turn_id==turn.id and item.type==ItemType.ERROR]
                    if not errors:
                        payload=public_error_event(turn.id, claimed.error_code)
                        item=await self.store.append_item(turn.thread_id,turn.id,ItemType.ERROR,
                            status="failed",summary=payload["detail"],payload=payload,
                            lease_owner=self.instance_id,
                            recovery_generation=claimed.recovery_generation)
                        await self.store.append_event(turn.id,EventKind.ERROR,
                            payload,item_id=item.id,
                            lease_owner=self.instance_id,
                            recovery_generation=claimed.recovery_generation)
                await self._state(turn.id, target, sandbox_id="", error_code=claimed.error_code, error_detail=claimed.error_detail)
                await self._release_turn_lease_safely(turn.id,claimed.recovery_generation)
                self.leases.pop(turn.id, None)
                await self._advance_thread_queue(turn.thread_id, turn.id)
                return
            if claimed.state in {TurnState.RESTORING, TurnState.STARTING}:
                if claimed.state == TurnState.RESTORING and not claimed.sandbox_id and not claimed.runtime_execution_id:
                    self._schedule(turn.id)
                    return
                for sandbox in await self._turn_inventory(claimed):
                    await self.pool.retire(sandbox,turn_lease=(turn.id,self.instance_id,
                        claimed.recovery_generation))
                await self.store.append_event(turn.id, EventKind.WARNING, {
                    "code": "turn_recovered_before_harness_start", "generation": claimed.recovery_generation})
                await self._state(turn.id, TurnState.QUEUED, sandbox_id=""); self._schedule(turn.id); return
            if claimed.state in {TurnState.RUNNING, TurnState.AWAITING_USER, TurnState.DRAINING_INPUTS, TurnState.CHECKPOINTING} and claimed.runtime_execution_id:
                matches=[];candidates=[];durable_missing=not bool(claimed.sandbox_id)
                if claimed.sandbox_id:
                    try:durable=await self.pool.backend.get(self._turn_handle(claimed))
                    except SandboxNotFound:durable_missing=True
                    else:
                        matches=[durable]
                        if (durable.health_state=="ready" and await self.runtime.execution_status(
                                durable,claimed.runtime_execution_id) is not None):
                            candidates=[durable]
                if durable_missing:
                    matches=[]
                if candidates:
                    selected=candidates[0]
                    for duplicate in matches:
                        if duplicate.id!=selected.id:
                            await self.pool.retire(duplicate,turn_lease=(turn.id,self.instance_id,
                                claimed.recovery_generation))
                    await self.store.append_event(turn.id, EventKind.WARNING, {"code": "turn_runtime_reattached",
                        "generation": claimed.recovery_generation, "runtime_sequence": claimed.runtime_sequence})
                    event("turn.runtime.reattached",turn_id=turn.id,thread_id=turn.thread_id,generation=claimed.recovery_generation,runtime_sequence=claimed.runtime_sequence)
                    self._schedule(turn.id); return
                transient=[value for value in matches
                    if value.health_state in {"inventory","starting","unhealthy"}]
                if transient:
                    await self.store.append_event(turn.id,EventKind.WARNING,{
                        "code":"turn_runtime_not_ready",
                        "generation":claimed.recovery_generation,
                        "sandboxes":[{"id":value.id,"health":value.health_state,
                            "detail":value.health_error} for value in transient]})
                    await self._release_turn_lease_safely(
                        turn.id,claimed.recovery_generation)
                    self.leases.pop(turn.id,None)
                    return
                for sandbox in matches:
                    await self.pool.retire(sandbox,turn_lease=(turn.id,self.instance_id,
                        claimed.recovery_generation))
            await self.store.append_event(turn.id, EventKind.ERROR, public_error_event(
                turn.id, "turn_interrupted_during_harness_execution"),
                lease_owner=self.instance_id, recovery_generation=claimed.recovery_generation)
            event("turn.recovery.unavailable",level=logging.ERROR,turn_id=turn.id,generation=claimed.recovery_generation)
            await self.store.complete_agent_item(turn.id, "interrupted")
            await self._state(turn.id, TurnState.FAILED, sandbox_id="", error_code="turn_interrupted_during_harness_execution",
                error_detail="Harness execution was interrupted and was not replayed because external side effects may already exist")
            await self._release_turn_lease_safely(turn.id,claimed.recovery_generation)
            self.leases.pop(turn.id, None)
            await self._advance_thread_queue(turn.thread_id, turn.id)
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)

    @observed("input.deliver")
    async def try_deliver_input(self, value) -> bool:
        if not self.execution_enabled:
            # The API never owns a sandbox. Wake the lease holder after commit.
            if self.store.events:
                await self.store.events.publish_turn_ready(value.turn_id)
            return False
        async with self.input_lock(value.turn_id):
            sandbox = self.active_sandboxes.get(value.turn_id)
            turn = await self.store.get_turn(value.turn_id)
            if (not sandbox or not turn or turn.state != TurnState.RUNNING or turn.cancel_requested
                    or turn.lease_owner!=self.instance_id or turn.recovery_generation!=self.leases.get(turn.id)
                    or not turn.runtime_execution_id):
                return False
            project_files = await self._register_project_attachments(
                turn.thread_id, turn.id, value.attachments,
            )
            await self._materialize_project_files(sandbox, project_files)
            await self._materialize_attachments(sandbox, value.attachments)
            prepared=await self.store.prepare_turn_input_artifacts(value.id,
                turn_id=turn.id,execution_id=turn.runtime_execution_id,
                lease_owner=self.instance_id,recovery_generation=turn.recovery_generation,reserve_live=True)
            if not prepared:return False
            try:
                delivery_mode = await self.runtime.append_input(sandbox, message=value.message,
                    attachments=value.attachments, reasoning_effort=turn.reasoning_effort,
                    execution_id=turn.runtime_execution_id, input_id=value.id)
            except Exception:
                # A lost HTTP acknowledgement is not a rejection.
                await self.store.set_input_status(value.id,"unknown","delivery_unconfirmed",
                    execution_id=turn.runtime_execution_id,lease_owner=self.instance_id,
                    recovery_generation=turn.recovery_generation)
                return False
            if not delivery_mode:
                await self.store.release_rejected_input(value.id,turn.id,turn.runtime_execution_id,
                    self.instance_id,turn.recovery_generation)
                return False
            current = await self.store.get_turn(value.turn_id)
            # An HTTP acceptance is not a completion receipt. The result's
            # explicit input_ids determine whether this input was applied.
            if current and current.state in {TurnState.RUNNING, TurnState.AWAITING_USER}:
                await self.store.set_input_status(value.id, "delivered", delivery_mode,
                    execution_id=turn.runtime_execution_id,
                    lease_owner=self.instance_id,
                    recovery_generation=self.leases.get(value.turn_id))
            return bool(delivery_mode)

    @observed("interaction.respond")
    async def respond_interaction(self, interaction_id: str, owner_id: str, value) -> object:
        response = {"action": value.action, "answers": value.answers}
        interaction, claimed = await self.store.claim_interaction_response(
            interaction_id, owner_id, value.idempotency_key, response,
            claim_owner=self.instance_id if self.execution_enabled else "",
            lease_seconds=30 if self.execution_enabled else 0,
        )
        if not claimed:
            return interaction
        if interaction.kind == "approval" and value.action not in {"approve", "reject"}:
            await self.store.finish_interaction_response(
                interaction_id, delivered=False,
                claim_owner=self.instance_id if self.execution_enabled else "")
            raise ValueError("Approval requires approve or reject")
        if interaction.kind == "question" and (value.action != "answer" or not value.answers):
            await self.store.finish_interaction_response(
                interaction_id, delivered=False,
                claim_owner=self.instance_id if self.execution_enabled else "")
            raise ValueError("Question requires at least one answer")
        if not self.execution_enabled:
            if self.store.events:
                await self.store.events.publish_turn_ready(interaction.turn_id)
            return interaction
        return await self._deliver_interaction_response(interaction,response,raise_errors=True)

    async def _deliver_interaction_response(self,interaction,response,*,raise_errors:bool):
        turn = await self.store.get_turn(interaction.turn_id)
        sandbox = self.active_sandboxes.get(interaction.turn_id)
        if (not turn or not sandbox or turn.runtime_execution_id != interaction.runtime_execution_id):
            await self.store.finish_interaction_response(
                interaction.id, delivered=None, claim_owner=self.instance_id)
            if raise_errors:raise RuntimeError("interaction_runtime_unavailable")
            return interaction
        try:
            delivered = await self.runtime.respond_interaction(
                sandbox, interaction.runtime_interaction_id, response,
            )
        except Exception as exc:
            await self.store.finish_interaction_response(
                interaction.id, delivered=False, claim_owner=self.instance_id)
            if raise_errors:raise RuntimeError("interaction_delivery_failed") from exc
            return interaction
        current = await self.store.finish_interaction_response(
            interaction.id, delivered=delivered, claim_owner=self.instance_id)
        if delivered is None:
            if raise_errors:raise RuntimeError("interaction_delivery_unknown")
            return current
        if not delivered:
            if raise_errors:raise RuntimeError("interaction_transport_unsupported")
            return current
        await self.store.finish_interaction_item(interaction.turn_id,interaction.id,response)
        if await self.store.resume_interaction_turn(interaction.turn_id, interaction.runtime_execution_id):
            await self.store.append_event(interaction.turn_id, EventKind.STATE, {"state": TurnState.RUNNING.value})
            wake=self.input_wakes.get(interaction.turn_id)
            if wake:wake.set()
        return current

    async def deliver_pending_interaction_responses(self,limit:int=20)->int:
        if not self.execution_enabled:return 0
        values=await self.store.claim_pending_interaction_responses(
            self.instance_id,limit=limit,lease_seconds=30)
        delivered=0
        for interaction in values:
            current=await self._deliver_interaction_response(
                interaction,interaction.response,raise_errors=False)
            if current.status=="responded":delivered+=1
        return delivered

    async def _background_sandbox(self, turn) -> object | None:
        sandbox=self.active_sandboxes.get(turn.id)
        if sandbox:return sandbox
        if (turn.state in TERMINAL or not turn.sandbox_handle_json
                or not turn.runtime_execution_id):
            return None
        try:sandbox=await self.pool.backend.get(self._turn_handle(turn))
        except SandboxNotFound:return None
        if sandbox.id!=turn.sandbox_id:return None
        sandbox.thread_id=turn.thread_id;sandbox.turn_id=turn.id
        return sandbox

    async def background_jobs(self, turn_id: str, owner_id: str) -> list[dict]:
        turn = await self.store.get_turn_for_owner(turn_id, owner_id)
        if not turn:
            raise KeyError("turn_not_found")
        sandbox = await self._background_sandbox(turn)
        if not sandbox:
            return []
        return [job for job in await self.runtime.background_jobs(sandbox)
            if job.get("execution_id")==turn.runtime_execution_id]

    async def cancel_background_job(self, turn_id: str, job_id: str, owner_id: str) -> dict:
        turn = await self.store.get_turn_for_owner(turn_id, owner_id)
        if not turn:
            raise KeyError("turn_not_found")
        sandbox = await self._background_sandbox(turn)
        if not sandbox:
            raise RuntimeError("background_runtime_unavailable")
        return await self.runtime.cancel_background_job(sandbox, job_id)

    async def stop_background_service(self, turn_id: str, job_id: str, owner_id: str) -> dict:
        turn = await self.store.get_turn_for_owner(turn_id, owner_id)
        if not turn:
            raise KeyError("turn_not_found")
        sandbox = await self._background_sandbox(turn)
        if not sandbox:
            raise RuntimeError("background_runtime_unavailable")
        return await self.runtime.stop_background_service(sandbox, job_id)

    @observed("turn.submit")
    async def submit(self, thread_id: str, value: TurnCreate, *, network_access: str = "restricted",
                     internal: bool = False, account_owner: str = "",
                     browser_owner: str = "", reference_origin: TurnView | None = None) -> TurnView:
        if sum(item.size for item in value.attachments) > self.settings.max_attachment_bytes:
            raise ValueError("Attachments exceed the Turn byte limit")
        thread = await self.store.get_thread(thread_id)
        if not thread:
            raise KeyError("thread_not_found")
        control = await self.store.get_sandbox_control(thread_id, thread.owner_id)
        if control and control["state"] in {"user_controlled", "releasing"} and control["expires_at"] > now():
            raise RuntimeError("sandbox_takeover_active")
        if value.harness is not None and value.harness != thread.harness:
            raise ValueError("Harness is fixed for this conversation; create a new conversation to switch Harness")
        resolved = self.catalog.resolve(thread.harness, value.model or thread.model,
            value.reasoning_level or thread.reasoning_level)
        if (internal and reference_origin and reference_origin.thread_id == thread_id
                and self.reference_switch.complete()
                and reference_origin.runtime_code_bundle_digest == self.reference_switch.reference_code_digest
                and reference_origin.runtime_bundle_digest == self.reference_switch.reference_content_digest):
            browser_owner = thread.owner_id
            if reference_origin.network_access == "public":
                account_owner = thread.owner_id
        code_digest, content_digest = self.reference_switch.select(thread.owner_id,
            self.settings.runtime_code_bundle_digest, self.settings.runtime_bundle_digest,
            account_owner=account_owner, browser_owner=browser_owner)
        turn, created, start_now = await self.store.create_turn(thread_id, value, resolved, thread.owner_id,
            traceparent=carrier().get("traceparent", ""), network_access=network_access, internal=internal,
            runtime_image_digest=self.pool.images[resolved.harness],
            runtime_code_bundle_digest=code_digest, runtime_bundle_digest=content_digest)
        if created and not internal:
            attached=await self.store.attach_suppressed_job_context(turn.id)
            attached+=await self.store.attach_undelivered_internal_context(turn.id)
            if attached:
                turn = await self.store.get_turn(turn.id)
            if (self.workspace_policy and network_access=='public'
                    and self.workspace_policy.provisioning.sandbox_access_trigger):
                try:
                    await self.store.ensure_persistent_workspace(thread.owner_id,
                        self.workspace_policy,authenticated=True)
                except Exception as exc:
                    event('persistent_workspace.ensure_failed',level=logging.WARNING,
                        provider=self.workspace_policy.provider,exc=exc)
        event("turn.accepted",thread_id=thread_id,turn_id=turn.id,harness=turn.harness,model=turn.model,reasoning_effort=turn.reasoning_effort,reused=not created,state=turn.state)
        if created and start_now:
            if self.admits_ready_turns:
                await self._dispatch_ready_turns()
            else:
                self._schedule(turn.id)
            if not self.execution_enabled and self.store.events:
                await self.store.events.publish_turn_ready(turn.id)
        return turn

    async def delete_thread(self, thread_id: str, owner_id: str) -> None:
        async with self.thread_lock(thread_id):
            thread = await self.store.get_thread(thread_id, owner_id)
            if not thread:
                raise KeyError("thread_not_found")
            if await self.store.get_sandbox_control(thread_id, owner_id):
                raise RuntimeError("sandbox_takeover_active")
            turns = await self.store.list_turns(thread_id, owner_id)
            if any(turn.id in self.tasks or turn.id in self.active_sandboxes for turn in turns):
                raise RuntimeError("active_thread_cannot_be_deleted")
            result = await self.store.begin_thread_lifecycle(thread_id, owner_id, "delete")
            if result.state == "refused":
                raise RuntimeError(result.error_code)
            return result

    async def set_thread_archived(self, thread_id: str, owner_id: str, *, archived: bool):
        async with self.thread_lock(thread_id):
            if not await self.store.get_thread(thread_id, owner_id):
                raise KeyError("thread_not_found")
            if archived and await self.store.get_sandbox_control(thread_id, owner_id):
                raise RuntimeError("sandbox_takeover_active")
            result = await self.store.begin_thread_lifecycle(
                thread_id, owner_id, "archive" if archived else "unarchive")
            if result.state == "refused":
                raise RuntimeError(result.error_code)
            if result.state == "pending":
                return result
            return await self.store.get_thread(thread_id, owner_id)

    @observed("turn.cancel")
    async def cancel(self, turn_id: str) -> None:
        turn = await self.store.request_turn_cancel(turn_id)
        await self.store.append_event(turn_id, EventKind.WARNING, {"code": "cancel_requested"})
        task = self.tasks.get(turn_id)
        if (task and not task.cancelling() and turn_id not in self.cancellation_handlers
                and turn.state != TurnState.CLEANING):
            task.cancel()
        if turn.state == TurnState.CANCELLED:
            await self.store.append_event(turn_id, EventKind.STATE, {"state": turn.state.value})
            await self._advance_thread_queue(turn.thread_id, turn.id)

    async def pause_thread(self, thread_id: str, owner_id: str):
        control = await self.store.request_thread_pause(thread_id, owner_id)
        participants = await self.store.list_pause_participants(thread_id, control.generation)
        for participant in participants:
            if participant.kind != "primary_harness" or participant.state.value != "REQUESTED":
                continue
            await self.store.append_event(participant.participant_id, EventKind.WARNING,
                {"code": "pause_requested", "generation": control.generation})
            task = self.tasks.get(participant.participant_id)
            if (task and not task.cancelling()
                    and participant.participant_id not in self.cancellation_handlers):
                task.cancel()
        return await self.store.get_thread_control(thread_id, owner_id)

    async def _state(self, turn_id: str, state: TurnState, **kwargs) -> TurnView:
        generation = self.leases.get(turn_id)
        turn = await self.store.set_turn_state(turn_id, state, **kwargs,
            lease_owner=self.instance_id if generation is not None else None,
            recovery_generation=generation)
        await self.store.append_event(turn_id, EventKind.STATE, {"state": turn.state.value},
            lease_owner=self.instance_id if generation is not None else None,
            recovery_generation=generation)
        event("turn.state.changed",turn_id=turn_id,thread_id=turn.thread_id,state=turn.state,
            state_after=turn.state,generation=generation or 0,error_code=turn.error_code,
            failure_stage=turn.error_phase, troubleshooting_id=turn.troubleshooting_id,
            failure_origin=failure_origin(turn.error_code) if turn.error_code else None)
        return turn

    async def _environment_phase(self,turn_id:str,phase:str,*,current:int=0,total:int=0,
            bytes_current:int=0,bytes_total:int=0):
        generation=self.leases.get(turn_id)
        if generation is None:raise RuntimeError("turn_environment_phase_without_lease")
        return await self.store.set_turn_environment_phase(turn_id,phase,current=current,total=total,
            bytes_current=bytes_current,bytes_total=bytes_total,
            lease_owner=self.instance_id,recovery_generation=generation)

    async def _acquire_for_turn(self, thread, turn, workspace):
        if self.closing:
            raise asyncio.CancelledError()
        started_at, phase = await self.store.turn_sandbox_allocation_window(turn.id)
        if started_at is None:
            started = await self._environment_phase(turn.id, "allocating_sandbox")
            started_at, phase = utc_datetime(started.created_at), "allocating_sandbox"
        acquisition = {"reconciling": phase == "reconciling_sandbox"}
        remaining = self.settings.primary_sandbox_allocation_timeout_seconds - (now() - started_at).total_seconds()
        async def allocation_timeout():
            # The deadline can cancel create before the adapter reports its
            # unknown outcome. A persisted intent still blocks this Thread.
            unresolved = acquisition["reconciling"]
            ledger = self.pool.ownership
            if not unresolved and ledger:
                record = await ledger.get(ledger.identity(self.pool.backend.provider, turn.id))
                unresolved = bool(record and record["thread_id"] == thread.id
                    and record["state"] != "RELEASED" and not record["handle"])
            error = SandboxAllocationReconciliationTimeout if unresolved else SandboxAllocationTimeout
            return error(error.error_code)

        if remaining <= 0:
            raise await allocation_timeout()
        deadline = asyncio.timeout(remaining)
        try:
            async with deadline:
                return await self._acquire_with_reconciliation(
                    thread, turn, workspace, phase, acquisition)
        except TimeoutError as exc:
            if not deadline.expired():
                raise
            raise await allocation_timeout() from exc

    async def _acquire_with_reconciliation(self, thread, turn, workspace, phase, acquisition):
        while True:
            if self.closing:
                raise asyncio.CancelledError()
            try:
                settled = asyncio.get_running_loop().create_future()
                self._pending_sandbox_acquisitions[turn.id] = settled
                try:
                    sandbox = await self.pool.acquire(
                        thread_id=thread.id,turn_id=turn.id,harness=turn.harness,
                        environment={},image=turn.runtime_image_digest or
                        self.settings.image_for(turn.harness.value),
                        ownership_owner_id=thread.owner_id,workspace=workspace)
                finally:
                    self._pending_sandbox_acquisitions.pop(turn.id, None)
                    if not settled.done():settled.set_result(None)
                if phase == "retiring_sandbox":
                    await self._environment_phase(turn.id, "allocating_sandbox")
                return sandbox
            except (SandboxCreateOutcomeUnknown, SandboxProviderUnavailable) as exc:
                if isinstance(exc, SandboxProviderUnavailable) and phase != "reconciling_sandbox":
                    # A restarted Worker can lose the first reconciliation read
                    # before the previous Worker persisted its phase event.
                    ledger=self.pool.ownership
                    if not ledger:
                        raise
                    pending=await ledger.get(ledger.identity(self.pool.backend.provider,turn.id))
                    if (not pending or pending["thread_id"]!=thread.id or pending["state"]!="CREATING"
                            or pending["handle"]):
                        raise
                acquisition["reconciling"] = True
                if phase != "reconciling_sandbox":
                    await self._environment_phase(turn.id, "reconciling_sandbox")
                    phase = "reconciling_sandbox"
                    event("turn.sandbox.reconciliation_wait", level=logging.WARNING,
                        turn_id=turn.id, generation=self.leases[turn.id],
                        error_code="sandbox_creation_outcome_unknown")
                if not self.pool.ownership:
                    # Without durable identity another call could issue a fresh create.
                    await asyncio.Future()
                await asyncio.sleep(self.settings.primary_sandbox_reconcile_seconds)
                current=await self.store.get_turn(turn.id)
                if not current or current.cancel_requested:
                    raise asyncio.CancelledError()
                if (current.runtime_execution_id or current.state!=TurnState.RESTORING
                        or not await self.store.owns_turn_lease(turn.id,self.instance_id,self.leases[turn.id])):
                    raise asyncio.CancelledError()
                continue
            except (RuntimeError, ValueError) as exc:
                if (str(exc) not in {"sandbox_retained_cleanup_claimed",
                        "sandbox_ownership_binding_conflict",
                        "sandbox_creation_requires_reconciliation"}
                        or not self.pool.ownership
                        or not await self.pool.ownership.thread_cleanup_pending(
                            thread.owner_id, thread.id)):
                    raise
                if phase != "retiring_sandbox":
                    await self._environment_phase(turn.id, "retiring_sandbox")
                    phase = "retiring_sandbox"
                current = await self.store.get_turn(turn.id)
                if current and current.cancel_requested:
                    raise asyncio.CancelledError()
                await asyncio.sleep(0.5)

    async def _heartbeat(self, turn_id: str, generation: int) -> None:
        renewal = SandboxRenewal(self.settings, self.pool.backend.provider)
        async def provider_loop():
            while True:
                await asyncio.sleep(renewal.interval)
                try:
                    if not await self._database_call(self.store.owns_turn_lease(
                            turn_id,self.instance_id,generation)):
                        return
                    turn=await self._database_call(self.store.get_turn(turn_id))
                except Exception as exc:
                    event("sandbox.renew.lease_check_failed",level=logging.WARNING,
                        turn_id=turn_id,exc=exc)
                    continue
                sandbox=self.active_sandboxes.get(turn_id)
                if not sandbox or not turn or turn.state==TurnState.CLEANING:
                    continue
                lock=self._provider_renew_locks.setdefault(turn_id,asyncio.Lock())
                async with lock:
                    if turn_id in self._provider_renew_stopped:
                        continue
                    try:
                        await renewal.check(self.pool.backend,sandbox,force_check=True)
                    except SandboxNotFound:
                        event("sandbox.renew.not_found",level=logging.ERROR,
                            turn_id=turn_id,sandbox_id=sandbox.id)
                        task=self.tasks.get(turn_id) or self.reconciliation_tasks.get(turn_id)
                        if task and not task.cancelling() and turn_id not in self.cancellation_handlers:
                            task.cancel()
                        return
                    except Exception as exc:
                        event("sandbox.renew.failed",level=logging.WARNING,turn_id=turn_id,
                            sandbox_id=sandbox.id,exc=exc)
        provider_task=asyncio.create_task(provider_loop(),name="turn-provider-renew-"+turn_id)
        try:
            while True:
                await asyncio.sleep(self.settings.turn_heartbeat_seconds)
                renewed = await self._database_call(self.store.renew_turn_lease(
                    turn_id, self.instance_id, generation, self.settings.turn_lease_seconds,
                ))
                if not renewed:
                    event("turn.lease.lost",level=logging.WARNING,turn_id=turn_id,generation=generation)
                    task = self.tasks.get(turn_id)
                    task = task or self.reconciliation_tasks.get(turn_id)
                    if task and not task.cancelling() and turn_id not in self.cancellation_handlers:
                        task.cancel()
                    return
                turn = await self._database_call(self.store.get_turn(turn_id))
                task = self.tasks.get(turn_id)
                task = task or self.reconciliation_tasks.get(turn_id)
                pause_requested = bool(turn and turn.state != TurnState.CLEANING
                    and await self._database_call(self.store.pause_requested_for_turn(
                        turn.thread_id, turn_id)))
                if (turn and (turn.cancel_requested or pause_requested)
                        and turn.state != TurnState.CLEANING
                        and turn_id not in self.cancellation_handlers
                        and task and not task.cancelling()):
                    task.cancel()
        finally:
            provider_task.cancel()
            await asyncio.gather(provider_task,return_exceptions=True)

    @staticmethod
    async def _database_call(operation):
        """Finish a database operation before propagating even repeated cancellation."""
        task=asyncio.create_task(operation)
        cancelled=False
        while not task.done():
            try:await asyncio.shield(task)
            except asyncio.CancelledError:cancelled=True
            except Exception:
                if not cancelled:raise
                break
        if cancelled:
            # Retrieve any exception before preserving the caller's cancellation.
            if not task.cancelled():task.exception()
            raise asyncio.CancelledError()
        return task.result()

    async def _release_turn_lease_safely(self,turn_id:str,generation:int)->None:
        async def release_and_forget():
            await self.store.release_turn_lease(turn_id,self.instance_id,generation)
            if self.leases.get(turn_id)==generation:self.leases.pop(turn_id,None)
        await self._database_call(release_and_forget())

    async def _claim_turn_safely(self,turn_id:str):
        async def claim_and_record():
            if self.admits_ready_turns:
                claimed = await self.store.claim_turn(turn_id, self.instance_id,
                    self.settings.turn_lease_seconds, require_admission=True)
            else:
                claimed=await self.store.claim_turn(
                    turn_id,self.instance_id,self.settings.turn_lease_seconds,
                    owner_limit=self.settings.turn_owner_concurrency)
            if claimed:self.leases[turn_id]=claimed.recovery_generation
            return claimed
        try:return await self._database_call(claim_and_record())
        except BaseException:
            generation=self.leases.get(turn_id)
            if generation is not None:
                await self._release_turn_lease_safely(turn_id,generation)
                self.leases.pop(turn_id,None)
            raise

    async def _record_runtime_event(self, thread_id: str, turn_id: str, value: RuntimeEvent,
                                    execution_id: str = ""):
        generation = self.leases.get(turn_id)
        if value.kind not in {EventKind.TEXT_DELTA, EventKind.TOOL_OUTPUT}:
            event("runtime.event.received",thread_id=thread_id,turn_id=turn_id,execution_id=execution_id,runtime_sequence=value.runtime_sequence,tool_id=value.payload.get("tool_use_id"),reason=value.kind.value)
        recorded=await self.store.persist_runtime_event(thread_id, turn_id, value, execution_id,
            lease_owner=self.instance_id if generation is not None else None,
            recovery_generation=generation)
        if value.kind==EventKind.STEP_FINISHED and value.payload.get("input_completed"):
            for input_id in value.payload.get("input_ids") or []:
                if input_id!=turn_id:
                    await self.store.set_input_status(input_id,"applied",
                        execution_id=execution_id,
                        lease_owner=self.instance_id if generation is not None else None,
                        recovery_generation=generation)
        return recorded

    def _runtime_stream_buffer(self,thread_id:str,turn_id:str,execution_id:str,sandbox,*,live=True):
        async def persist(value):
            return await self._record_runtime_event(thread_id,turn_id,value,execution_id)
        async def publish(value):
            if self.store.events:
                await self.store.events.publish_live('turn',turn_id,value)
        async def acknowledge(sequence):
            await self.runtime.acknowledge_execution(sandbox,execution_id,sequence)
        return RuntimeStreamBuffer(execution_id=execution_id,persist_event=persist,
            persist_seconds=self.settings.stream_persist_seconds,
            live_seconds=self.settings.stream_live_publish_seconds,
            publish_live=publish if live else None,acknowledge=acknowledge)

    async def _forward_live_inputs(self,turn_id,execution_id,sandbox,wake,stop):
        """One ordered writer per attached runtime. Hints carry no user data."""
        sent=set()
        notice_cursor=None
        generation=self.leases[turn_id]
        while not stop.is_set():
            await wake.wait()
            wake.clear()
            if stop.is_set():return
            try:
                turn=await self.store.get_turn(turn_id)
                if not turn or turn.runtime_execution_id!=execution_id:return
                if turn.state==TurnState.AWAITING_USER:
                    values=await self.store.claim_pending_interaction_responses(
                        self.instance_id,turn_id=turn_id,generation=generation)
                    for interaction in values:
                        await self._deliver_interaction_response(
                            interaction,interaction.response,raise_errors=False)
                    continue
                if turn.state!=TurnState.RUNNING or turn.cancel_requested:continue
                while not stop.is_set():
                    pending=await self.store.next_pending_input(turn_id)
                    if not pending:break
                    if not await self.try_deliver_input(pending):
                        break
                if stop.is_set():return
                if pending:continue
                async with self.input_lock(turn_id):
                    effort,notices,next_cursor=await self.store.live_job_notices(
                        turn_id,execution_id,self.instance_id,generation,after=notice_cursor,sent=sent)
                    for identity,message in notices:
                        if stop.is_set():return
                        mode=await self.runtime.append_input(sandbox,message=message,attachments=[],
                            reasoning_effort=effort,execution_id=execution_id,input_id=identity)
                        if not mode:break
                        sent.add(identity)
                    else:
                        # Only advance after the page was accepted. Release the lock
                        # and recheck user input between pages, even with one wake.
                        notice_cursor=next_cursor
                        if notice_cursor is not None:
                            wake.set()
            except Exception as exc:
                event("turn.live_input.deferred",turn_id=turn_id,level=logging.WARNING,exc=exc)

    async def _consume_runtime_stream(self,stream,*,thread_id:str,turn_id:str,
                                      execution_id:str,sandbox):
        task_lookup = getattr(self.store, "is_internal_task", None)
        live = not (task_lookup and await task_lookup(thread_id))
        buffer=self._runtime_stream_buffer(thread_id,turn_id,execution_id,sandbox,live=live)
        writer=None
        first=True
        if self.recovery_task and turn_id in self.leases:
            wake=asyncio.Event()
            stop=asyncio.Event()
            self.input_wakes[turn_id]=wake
            writer=asyncio.create_task(self._forward_live_inputs(turn_id,execution_id,sandbox,wake,stop))
            wake.set()
        try:
            async for value in stream:
                if isinstance(value,RuntimeResult):
                    await buffer.flush()
                    if value.runtime_sequence:
                        generation=self.leases.get(turn_id)
                        if generation is not None:
                            await self.store.update_runtime_sequence(turn_id,value.runtime_sequence,
                                self.instance_id,generation)
                    return value
                if first and writer:
                    # The first frame proves Runtime acceptance after a startup race.
                    first=False
                    wake.set()
                await buffer.add(value)
            await buffer.flush();return None
        except asyncio.CancelledError:
            await buffer.abandon();raise
        except BaseException:
            await buffer.flush();raise
        finally:
            if writer:
                self.input_wakes.pop(turn_id,None)
                stop.set()
                wake.set()
                if asyncio.current_task().cancelling():writer.cancel()
                await asyncio.gather(writer,return_exceptions=True)

    @observed("input.materialize")
    async def _materialize_attachments(self,sandbox,attachments,turn_id="")->None:
        total_count=len(attachments);total_bytes=sum(value.size for value in attachments)
        completed_bytes=0;reported_bytes=0;report_step=max(4*1024*1024,
            (total_bytes+19)//20 if total_bytes else 0)
        if turn_id:await self._environment_phase(turn_id,"materializing_input",
            total=total_count,bytes_total=total_bytes)
        for index,attachment in enumerate(attachments):
            data = await asyncio.to_thread(self.objects.get, attachment.object_ref, maximum=self.settings.max_attachment_bytes)
            if len(data) != attachment.size:
                raise ValueError("Attachment size does not match its immutable record")
            async def progress(transferred):
                nonlocal reported_bytes
                current=completed_bytes+min(max(0,transferred),attachment.size)
                if current<total_bytes and current-reported_bytes<report_step:return
                reported_bytes=current
                await self._environment_phase(turn_id,"materializing_input",current=index,
                    total=total_count,bytes_current=current,bytes_total=total_bytes)
            try:await self.runtime.put_attachment(sandbox,attachment.name,data,attachment.mime,
                progress=progress if turn_id else None)
            except httpx.HTTPError as exc:
                raise RuntimeTransferError("attachment_transfer_failed") from exc
            completed_bytes+=attachment.size
            if turn_id:await self._environment_phase(turn_id,"materializing_input",
                current=index+1,total=total_count,bytes_current=completed_bytes,
                bytes_total=total_bytes)

    async def _configure_user_skills(self,sandbox,turn)->dict:
        skills=await self.store.turn_user_skills(turn.id)
        if not skills and (not sandbox.reused or not hasattr(self.runtime,"configure_user_skills")):
            return {"configured":True,"skill_count":0}
        if len(skills)>self.settings.user_skill_max_turn_count:
            raise RuntimeError("user_skill_turn_count_limit")
        total=sum(item["size"] for skill in skills for item in skill["files"])
        if total>self.settings.user_skill_max_turn_bytes:
            raise RuntimeError("user_skill_turn_size_limit")
        file_count=sum(len(skill["files"]) for skill in skills)
        if file_count:await self._environment_phase(turn.id,"restoring_user_skills",total=file_count,
            bytes_total=total)
        for skill in skills:
            manifest=skill["manifest"]
            skill["name"]=str(manifest.get("name") or skill["slug"])
            skill["description"]=str(manifest.get("description") or skill["name"])
            for item in skill["files"]:
                if item["object_ref"]!="sha256:"+item["sha256"]:
                    raise RuntimeError("user_skill_object_identity_invalid")
        async def load(item):
            content=await asyncio.to_thread(self.objects.get,item["object_ref"],
                maximum=self.settings.user_skill_max_file_bytes)
            if len(content)!=item["size"] or hashlib.sha256(content).hexdigest()!=item["sha256"]:
                raise RuntimeError("user_skill_object_digest_mismatch")
            return content
        async def progress(current,bytes_current):
            await self._environment_phase(turn.id,"restoring_user_skills",current=current,
                total=file_count,bytes_current=bytes_current,bytes_total=total)
        return await self.runtime.configure_user_skills(sandbox,skills,progress=progress,
            content_loader=load)

    async def _register_project_attachments(self, thread_id: str, turn_id: str, attachments) -> list:
        values = []
        generation = self.leases.get(turn_id)
        for attachment in attachments:
            value, _ = await self.store.register_project_file(thread_id,
                path="assets/" + attachment.name, source_type="upload", source_turn_id=turn_id,
                sha256=attachment.sha256, size=attachment.size, mime=attachment.mime,
                object_ref=attachment.object_ref, lease_owner=self.instance_id,
                recovery_generation=generation)
            values.append(value)
        return values

    @observed("workspace.materialize")
    async def _materialize_project_files(self, sandbox, files, *, turn_id:str="",
            phase:str="materializing_project_files") -> None:
        pending=list(files);concurrency=self.settings.runtime_project_file_concurrency
        maximum_staging_bytes=2*1024*1024*1024
        completed=0;completed_bytes=0;progress_lock=asyncio.Lock();total=len(pending)
        total_bytes=sum(value.size for value in pending);progress_step=max(1,(total+99)//100)

        if turn_id:await self._environment_phase(turn_id,phase,
            total=total,bytes_total=total_bytes)

        async def materialize(value):
            nonlocal completed,completed_bytes
            if (value.object_ref!="sha256:"+value.sha256 or value.size<0
                    or value.size>min(self.settings.max_artifact_bytes,maximum_staging_bytes)):
                raise ValueError("Project file does not match its immutable record")
            size=await asyncio.to_thread(self.objects.size,value.object_ref,
                maximum=self.settings.max_artifact_bytes)
            if size!=value.size:
                raise ValueError("Project file does not match its immutable record")
            receipt=await self.runtime.put_project_file_stream(sandbox,value.path,
                object_chunks(self.objects,value.object_ref,
                    maximum=self.settings.max_artifact_bytes),
                size=value.size,mime=value.mime)
            if (not isinstance(receipt,dict) or receipt.get("bytes")!=value.size
                    or receipt.get("sha256")!=value.sha256):
                raise ValueError("Project file does not match its immutable record")
            if turn_id:
                async with progress_lock:
                    completed+=1;completed_bytes+=value.size
                    if completed==total or completed%progress_step==0:
                        await self._environment_phase(turn_id,phase,
                            current=completed,total=total,bytes_current=completed_bytes,
                            bytes_total=total_bytes)

        while pending:
            batch=[];deferred=[];declared=0
            for value in pending:
                fits=(len(batch)<concurrency and declared+value.size<=maximum_staging_bytes)
                if fits:
                    batch.append(value);declared+=value.size
                else:deferred.append(value)
            if not batch:
                raise ValueError("Project file exceeds Runtime staging capacity")
            async with asyncio.TaskGroup() as group:
                for value in batch:group.create_task(materialize(value),
                    name="project-file-materialize-"+value.id)
            pending=deferred

    async def _delete_project_files(self,sandbox,files,*,turn_id:str)->None:
        total=len(files);total_bytes=sum(value["size"] for value in files)
        await self._environment_phase(turn_id,"deleting_project_files",total=total,
            bytes_total=total_bytes)
        completed=0;completed_bytes=0
        for offset in range(0,total,self.settings.runtime_project_file_concurrency):
            batch=files[offset:offset+self.settings.runtime_project_file_concurrency]
            receipts=await asyncio.gather(*(self.runtime.delete_project_file(
                sandbox,value["path"]) for value in batch))
            if any(not isinstance(receipt,dict) or not receipt.get("deleted")
                    for receipt in receipts):
                raise ValueError("Project file delete receipt mismatch")
            completed+=len(batch);completed_bytes+=sum(value["size"] for value in batch)
            await self._environment_phase(turn_id,"deleting_project_files",
                current=completed,total=total,bytes_current=completed_bytes,
                bytes_total=total_bytes)

    @staticmethod
    def _project_file_manifest(manifest)->dict[str,dict]|None:
        if (not isinstance(manifest,dict) or manifest.get("truncated")
                or manifest.get("unsafe") is not False
                or not isinstance(manifest.get("items"),list)):
            return None
        result={}
        for item in manifest["items"]:
            if (not isinstance(item,dict) or not isinstance(item.get("path"),str)
                    or not isinstance(item.get("size"),int) or item["size"]<0
                    or not isinstance(item.get("sha256"),str)
                    or len(item["sha256"])!=64 or item["path"] in result):
                return None
            result[item["path"]]={"path":item["path"],"size":item["size"],
                "sha256":item["sha256"]}
        return result

    @observed("workspace.project_files.prepare")
    async def _prepare_project_files(self,sandbox,files,*,turn_id:str)->dict:
        desired={value.path:value for value in files}
        if len(desired)!=len(files):raise ValueError("Duplicate Project file path")
        async def reset_all(reason:str):
            await self.runtime.reset_project_files(sandbox)
            await self._materialize_project_files(sandbox,files,turn_id=turn_id)
            return {"reused":0,"updated":0,"added":len(files),"deleted":0,
                "reset":True,"reason":reason}
        if not sandbox.reused:return await reset_all("fresh_sandbox")
        await self._environment_phase(turn_id,"verifying_project_files",
            total=len(files),bytes_total=sum(value.size for value in files))
        try:current=self._project_file_manifest(
            await self.runtime.project_file_manifest(sandbox))
        except Exception as exc:
            logger.warning("Managed Project File manifest unavailable sandbox=%s error=%s",
                sandbox.id,type(exc).__name__)
            return await reset_all("manifest_unavailable")
        if current is None:return await reset_all("manifest_untrusted")
        unchanged=[];updated=[];added=[]
        for path,value in desired.items():
            existing=current.get(path)
            if existing and (existing["size"],existing["sha256"])==(value.size,value.sha256):
                unchanged.append(value)
            elif existing:updated.append(value)
            else:added.append(value)
        deleted=[value for path,value in current.items() if path not in desired]
        if unchanged:
            await self._environment_phase(turn_id,"reusing_project_files",
                current=len(unchanged),total=len(unchanged),
                bytes_current=sum(value.size for value in unchanged),
                bytes_total=sum(value.size for value in unchanged))
        if deleted:await self._delete_project_files(sandbox,deleted,turn_id=turn_id)
        if updated:await self._materialize_project_files(sandbox,updated,turn_id=turn_id,
            phase="updating_project_files")
        if added:await self._materialize_project_files(sandbox,added,turn_id=turn_id,
            phase="adding_project_files")
        return {"reused":len(unchanged),"updated":len(updated),"added":len(added),
            "deleted":len(deleted),"reset":False,"reason":"incremental"}

    def _projectfs_capable(self)->bool:
        return bool(getattr(self.settings,"runtime_projectfs_enabled",False)
            and getattr(self.pool.backend.capabilities,"lazy_project_files_fuse",False))

    def _projectfs_provider_capable(self)->bool:
        return bool(getattr(self.pool.backend.capabilities,"lazy_project_files_fuse",False))

    @observed("workspace.projectfs.publish")
    async def _collect_projectfs_publishes(self,sandbox,thread_id:str,turn_id:str,*,
                                           seal:bool)->int:
        if not self._projectfs_provider_capable():return 0
        if seal:await self.runtime.seal_projectfs(sandbox)
        items=await self.runtime.projectfs_publishes(sandbox);published=0;total=0
        if len(items)>10_000:
            raise projectfs_error(ProjectFSErrorCode.PUBLISH_UNAVAILABLE,
                "The Runtime returned too many staged Project File versions")
        identities=set();sequences=set();validated=[]
        for item in items:
            path=str(item.get("source_path") or "") if isinstance(item,dict) else ""
            pure=PurePosixPath(path);identity=str(item.get("publish_id") or "") if isinstance(item,dict) else ""
            sequence=item.get("sequence") if isinstance(item,dict) else None
            if (not isinstance(item,dict) or not re.fullmatch(r"[0-9a-f]{32}",identity)
                    or identity in identities or sequence in sequences
                    or pure.is_absolute() or ".." in pure.parts or len(pure.parts)<2
                    or pure.parts[0] not in {"assets","artifacts"} or len(path)>1000
                    or not re.fullmatch(r"[0-9a-f]{64}",str(item.get("sha256") or ""))
                    or not isinstance(item.get("size"),int) or item["size"]<0
                    or not isinstance(sequence,int) or sequence<1
                    or not re.fullmatch(r"[0-9a-f]{32}",str(item.get("turn_id") or ""))
                    or len(str(item.get("mime") or ""))>255):
                raise projectfs_error(ProjectFSErrorCode.PUBLISH_UNAVAILABLE,
                    "The Runtime returned an invalid staged Project File version")
            identities.add(identity);sequences.add(sequence);validated.append(item)
        for item in sorted(validated,key=lambda value:value["sequence"]):
            remaining=self.settings.runtime_projectfs_cache_max_bytes-total
            if item["size"]>remaining:
                raise projectfs_error(ProjectFSErrorCode.PUBLISH_UNAVAILABLE,
                    "Staged Project File versions exceed the configured byte limit")
            staged=await self.runtime.projectfs_publish_content(sandbox,item["publish_id"],
                maximum=remaining)
            try:
                if staged.size!=item["size"] or staged.sha256!=item["sha256"]:
                    raise projectfs_error(ProjectFSErrorCode.OBJECT_IDENTITY_MISMATCH,
                        "A staged Project File version did not match its publication receipt")
                object_ref,digest=await asyncio.to_thread(self.objects.put_file,staged.path,
                    digest=staged.sha256,size=staged.size)
                path=item["source_path"];source_type=(
                    "upload" if path.startswith("assets/") else "artifact")
                value,created=await self.store.publish_project_file_version(thread_id,turn_id,
                    publish_id=item["publish_id"],source_turn_id=item["turn_id"],path=path,
                    source_type=source_type,sha256=digest,size=staged.size,
                    mime=str(item.get("mime") or mimetypes.guess_type(path)[0]
                        or "application/octet-stream"),object_ref=object_ref,
                    lease_owner=self.instance_id,recovery_generation=self.leases.get(turn_id))
                receipt=await self.runtime.acknowledge_projectfs_publish(
                    sandbox,item["publish_id"],digest)
                event("workspace.projectfs.version_published",turn_id=turn_id,
                    file_id=value.id,bytes=staged.size,
                    outcome="created" if created else "reused",
                    reason=("checkout_cleaned" if receipt.get("checkout_cleaned") is True
                        else "checkout_retained"))
                total+=staged.size;published+=1
            finally:staged.remove()
        return published

    @observed("workspace.projectfs.configure")
    async def _prepare_turn_project_files(self,sandbox,files,*,turn_id:str,
                                          generation:int)->dict:
        if not self._projectfs_capable():
            if getattr(self.pool.backend.capabilities,"lazy_project_files_fuse",False):
                await self.runtime.disable_projectfs(sandbox)
            return {"mode":"eager",**await self._prepare_project_files(
                sandbox,files,turn_id=turn_id)}
        entries=[]
        for value in files:
            if value.object_ref!="sha256:"+value.sha256:
                raise ValueError("Project file does not match its immutable record")
            entries.append({"project_file_id":value.project_file_id,"path":value.path,
                "object_ref":"sha256:"+value.sha256,"sha256":value.sha256,
                "size":value.size,"mime":value.mime,"version":value.version})
        total_bytes=sum(value.size for value in files)
        await self._environment_phase(turn_id,"mounting_project_files",
            total=len(files),bytes_total=total_bytes)
        result=await self.runtime.configure_projectfs(sandbox,turn_id=turn_id,
            generation=generation,entries=entries,
            cache_max_bytes=self.settings.runtime_projectfs_cache_max_bytes,
            fetch_timeout_seconds=self.settings.runtime_projectfs_fetch_timeout_seconds,
            mount_timeout_seconds=self.settings.runtime_projectfs_mount_timeout_seconds,
            fetch_concurrency=self.settings.runtime_projectfs_fetch_concurrency,
            fetch_chunk_bytes=self.settings.runtime_projectfs_fetch_chunk_bytes)
        if result.mounted:
            await self._environment_phase(turn_id,"mounting_project_files",
                current=len(files),total=len(files),bytes_current=total_bytes,
                bytes_total=total_bytes)
            event("workspace.projectfs.configured",turn_id=turn_id,files=result.files,
                bytes=result.bytes,outcome="success")
            return {"mode":"lazy","files":result.files,"bytes":result.bytes}
        failure=result.failure
        if (failure is None or not failure.fallback_allowed
                or not self.settings.runtime_projectfs_eager_fallback_enabled):
            if failure is not None:raise ProjectFSError(failure)
            raise RuntimeError("projectfs_configuration_missing_failure")
        await self.store.append_event(turn_id,EventKind.WARNING,{
            "code":"projectfs_fallback_eager","cause_code":failure.code.value,
            "detail":failure.reason},lease_owner=self.instance_id,
            recovery_generation=generation)
        event("workspace.projectfs.fallback",level=logging.WARNING,turn_id=turn_id,
            error_code=failure.code.value,outcome="eager")
        await self.runtime.disable_projectfs(sandbox)
        return {"mode":"eager","fallback":failure.code.value,
            **await self._prepare_project_files(sandbox,files,turn_id=turn_id)}

    async def _persist_checkpoint(self,sandbox,thread_id:str,turn_id:str,
            native_thread_id:str,partial:bool,downloads:list)->str:
        generation=self.leases.get(turn_id)
        async def progress(done,total):
            await self._environment_phase(turn_id,"saving_checkpoint",
                bytes_current=done,bytes_total=total)
        async with AsyncExitStack() as scope:
            options={}
            if isinstance(self.runtime,RuntimeClient):
                thread=await self.store.get_thread(thread_id)
                previous=thread.checkpoint_ref if thread else None
                options=dict(scope=scope,progress=None if partial else progress)
                if previous:
                    options["base"]=object_chunks(self.objects,previous,
                        maximum=self.settings.max_checkpoint_bytes)
            archive=await self.runtime.checkpoint(sandbox,maximum=self.settings.max_checkpoint_bytes,**options)
            downloads.append(archive)
            if not partial:
                await self._environment_phase(turn_id,"verifying_checkpoint",bytes_total=archive.size)
            checkpoint_ref, _ = await asyncio.to_thread(self.objects.put_file, archive.path,
                digest=archive.sha256, size=archive.size)
            staged=await self.store.stage_checkpoint_version(thread_id,checkpoint_ref,
                native_thread_id,size=archive.size,source_turn_id=turn_id,partial=partial,
                lease_owner=self.instance_id,recovery_generation=generation)
            try:
                verification=await asyncio.to_thread(verify_checkpoint_archive,archive.path,
                    expected_size=archive.size,expected_sha256=archive.sha256,
                    harness=sandbox.harness.value,native_thread_id=native_thread_id)
            except ValueError as exc:
                await self.store.invalidate_checkpoint_version(staged['id'],str(exc))
                raise
            await self.store.verify_checkpoint_version(staged['id'],verification)
            await self.store.activate_checkpoint_version(staged['id'],
                lease_owner=self.instance_id,recovery_generation=generation)
            try:
                accelerated=await self.runtime.publish_persistent_checkpoint(
                    sandbox,checkpoint_ref,archive.size,
                    **({"snapshot_id":archive.snapshot_id} if getattr(archive,"snapshot_id","") else {}))
                if accelerated:event('persistent_workspace.checkpoint_published',
                    thread_id=thread_id,turn_id=turn_id,bytes=archive.size)
            except Exception as exc:
                if (isinstance(exc,RuntimeTransferError)
                        and exc.error_code=='persistent_workspace_quota_exceeded'
                        and self.workspace_policy):
                    try:
                        thread=await self.store.get_thread(thread_id)
                        if thread:await self.store.request_persistent_workspace_expand(
                            thread.owner_id,self.workspace_policy)
                    except Exception as scheduling:
                        event('persistent_workspace.expand_schedule_failed',level=logging.WARNING,
                            thread_id=thread_id,turn_id=turn_id,exc=scheduling)
                event('persistent_workspace.checkpoint_publish_failed',level=logging.WARNING,
                    thread_id=thread_id,turn_id=turn_id,exc=exc)
            event("workspace.checkpoint.persisted",bytes=archive.size,partial=partial)
            return checkpoint_ref

    async def _stage_delivery(self,sandbox,item,downloads,prior):
        path=item["path"]
        size=item["size"]
        digest=item["sha256"]
        mime=item.get("mime") or mimetypes.guess_type(path)[0] or "application/octet-stream"
        entry=dict(path=path,size=size,sha256=digest,mime=mime)
        if prior and (prior.sha256,prior.size,prior.mime)==(digest,size,mime):
            # Never resolve an object reference from untrusted Runtime metadata.
            # The frozen same-Turn file is the only authorized reuse candidate.
            def verify_prior():
                hasher=hashlib.sha256()
                count=0
                for block in self.objects.iter_bytes(prior.object_ref,maximum=size):
                    count+=len(block)
                    hasher.update(block)
                return count==size and hasher.hexdigest()==digest
            try:
                if await asyncio.to_thread(verify_prior):
                    return {**entry,"object_ref":prior.object_ref},None
            except Exception:
                event("artifact.reuse.unavailable",reason="prior_unavailable")
        value=await self.runtime.artifact(sandbox,path,maximum=size)
        downloads.append(value)
        if size!=value.size or digest!=value.sha256:
            raise ValueError("runtime_artifact_identity_mismatch")
        ref,stored=await asyncio.to_thread(self.objects.put_file,value.path,
            digest=digest,size=size)
        if stored!=digest:
            raise ValueError("runtime_artifact_identity_mismatch")
        return {**entry,"object_ref":ref},value

    @observed("workspace.save")
    async def _save_workspace(self, sandbox, thread_id: str, turn_id: str,
                              native_thread_id: str, *, partial: bool = False) -> str:
        generation = self.leases.get(turn_id)
        downloads = [];checkpoint_ref="";publication_complete=False
        if partial:
            await self.store.mark_turn_artifacts_partial(turn_id, lease_owner=self.instance_id,
                recovery_generation=generation)
        try:
            await self._collect_projectfs_publishes(sandbox,thread_id,turn_id,
                seal=not partial)
            total = 0; runtime_artifacts = await self.runtime.artifacts(sandbox, turn_id)
            site_roots = {PurePosixPath(item["path"]).parent.as_posix()
                for item in runtime_artifacts if PurePosixPath(item["path"]).name.lower() == "index.html"}
            site_files: dict[str, dict[str, object]] = {root:{} for root in site_roots}
            sizes=[item.get("size") for item in runtime_artifacts]
            if any(type(n) is not int or n<0 for n in sizes):
                raise ValueError("runtime_artifact_identity_mismatch")
            if sum(sizes)>self.settings.max_artifact_bytes:
                raise RuntimeTransferError("artifact_too_large")
            count=len(runtime_artifacts)
            if len({item["path"] for item in runtime_artifacts})!=count:
                raise ValueError("runtime_artifact_identity_mismatch")
            frozen={}
            if count and not partial:
                await self._environment_phase(turn_id,"saving_outputs",total=count,bytes_total=sum(sizes))
                if not site_roots:
                    frozen={f.path:f for f in await self.store.turn_project_files(turn_id)
                            if f.source_type=="artifact"}
            width=min(16,max(1,self.settings.runtime_project_file_concurrency))
            reused=0
            last_progress=0
            total_size=sum(sizes)
            for offset in range(0,count,width):
                batch=runtime_artifacts[offset:offset+width]
                tasks=[asyncio.create_task(self._stage_delivery(sandbox,item,downloads,
                    None if item.get("cleanup_source") else frozen.get("artifacts/"+item["path"])))
                    for item in batch]
                try:
                    staged=await asyncio.gather(*tasks)
                except BaseException:
                    for task in tasks:task.cancel()
                    await asyncio.gather(*tasks,return_exceptions=True)
                    raise
                published=await self.store.publish_artifacts(thread_id,turn_id,
                    [entry for entry,_ in staged],partial=partial,
                    lease_owner=self.instance_id,recovery_generation=generation)
                for item,(entry,value),(artifact,project_file,_) in zip(batch,staged,published,strict=True):
                    path=entry["path"]
                    digest=entry["sha256"]
                    total+=entry["size"]
                    reused+=int(value is None)
                    event("artifact.persisted",artifact_id=artifact.id,bytes=entry["size"],partial=partial)
                    cleanup=item.get("cleanup_source")
                    if not partial and isinstance(cleanup,dict):
                        try:
                            if (artifact.sha256!=digest or project_file.sha256!=digest
                                    or artifact.size!=entry["size"] or project_file.size!=entry["size"]):
                                raise ValueError("delivery_source_identity_mismatch")
                            receipt=await self.runtime.cleanup_artifact_source(sandbox,
                                output_path=path,output_sha256=digest,
                                source_path=str(cleanup.get("source_path") or ""),
                                source_sha256=str(cleanup.get("source_sha256") or ""))
                            if not isinstance(receipt,dict) or not (
                                    receipt.get("cleaned") or receipt.get("absent")):
                                raise ValueError("delivery_source_cleanup_receipt_invalid")
                            event("artifact.source.cleaned",artifact_id=artifact.id,
                                reason="delivery_cleanup_source")
                        except Exception as exc:
                            logger.warning("Delivery source cleanup retained turn=%s error=%s",
                                turn_id,type(exc).__name__)
                            await self.store.append_event(turn_id,EventKind.WARNING,{
                                "code":"delivery_source_cleanup_failed",
                                "detail":"交付成果已保存，但工作区源副本暂未清理。"},
                                lease_owner=self.instance_id,recovery_generation=generation)
                    pure = PurePosixPath(path)
                    for root in site_roots:
                        root_path = PurePosixPath(root)
                        try: relative = pure.relative_to(root_path).as_posix()
                        except ValueError: continue
                        site_files[root][relative] = value.path
                completed=offset+len(batch)
                if not partial and (completed==count or completed-last_progress>=max(1,count//10)):
                    await self._environment_phase(turn_id,"saving_outputs",current=completed,
                        total=count,bytes_current=total,bytes_total=total_size)
                    last_progress=completed
            event("workspace.outputs.saved",count=count,bytes=total,reused_count=reused)
            if not partial:
                owner_id = await self.store.owner_id_for_thread(thread_id)
                for root, files in site_files.items():
                    try:
                        bundle, values = await asyncio.to_thread(build_site_archive_from_paths, files)
                        bundle_ref, digest = await asyncio.to_thread(self.objects.put, bundle)
                        if await self.store.site_draft_by_bundle(thread_id, digest):
                            continue
                        site_rows = []
                        for value in values:
                            object_ref, file_digest = await asyncio.to_thread(self.objects.put, value.data)
                            if file_digest != value.sha256: raise ValueError("site_file_identity_mismatch")
                            site_rows.append({"path":value.path,"sha256":value.sha256,"size":value.size,
                                "mime":value.mime,"object_ref":object_ref})
                        name = PurePosixPath(root).name if root not in {"", "."} else "互动站点"
                        slug = normalize_site_slug(name if name != "互动站点" else "site-" + turn_id[:8])
                        await self.store.create_site_draft(owner_id, thread_id, turn_id, name=name,
                            slug=slug, idempotency_key="artifact-site-" + digest,
                            archive_object_ref=bundle_ref, bundle_sha256=digest, archive_size=len(bundle),
                            file_count=len(values), total_size=sum(value.size for value in values),
                            expires_at=now() + timedelta(seconds=self.settings.site_draft_ttl_seconds),
                            public_base_path=self.settings.site_public_base_path, files=site_rows)
                        event("site.draft.auto_created",turn_id=turn_id,files=len(values),bytes=len(bundle))
                    except ValueError as exc:
                        event("site.draft.auto_skipped",level=logging.WARNING,turn_id=turn_id,
                            error_code=str(exc)[:100])
            publication_complete=True
            checkpoint_ref=await self._persist_checkpoint(sandbox,thread_id,turn_id,
                native_thread_id,partial,downloads)
            return checkpoint_ref
        except BaseException:
            if not publication_complete:
                try:checkpoint_ref=await self._persist_checkpoint(sandbox,thread_id,turn_id,
                    native_thread_id,partial,downloads)
                except BaseException as exc:
                    logger.warning("Fallback checkpoint after publication failure unavailable turn=%s error=%s",
                        turn_id,type(exc).__name__)
            raise
        finally:
            for value in downloads:
                value.remove()

    async def _collect_runtime_logs(self, sandbox) -> None:
        target=telemetry()
        if target is None or not hasattr(self.runtime,"diagnostics"):return
        from sandbox_harness.common.observability.telemetry_ingest import (import_snapshot)
        if not isinstance(self._runtime_diagnostics,OrderedDict):
            self._runtime_diagnostics=OrderedDict(self._runtime_diagnostics)
        previous=self._runtime_diagnostics.pop(sandbox.id,None)
        after=previous.cursor if previous else 0
        previous_instance=previous.instance_id if previous else ''
        baseline=dict(previous.counters) if previous else {}
        count=0;stats={};instance_id=previous_instance
        try:
            async with asyncio.timeout(5):
                for _ in range(20):
                    snapshot=await self.runtime.diagnostics(sandbox,after)
                    current_instance=str(snapshot.get("instance_id") or "unknown")[:160]
                    if previous_instance and current_instance!=previous_instance:
                        after=0;baseline={};previous_instance=''
                        snapshot=await self.runtime.diagnostics(sandbox,after)
                        current_instance=str(snapshot.get("instance_id") or "unknown")[:160]
                    instance_id=current_instance
                    stats=snapshot.get("stats",{})
                    retained_from=max(1,int(snapshot.get("retained_from",1)))
                    if retained_from>after+1:
                        event("runtime.logs.window",retained_from=retained_from,
                            reason="runtime_cursor_rotated")
                        after=retained_from-1
                    rows=snapshot.get("records",[])
                    if not rows:break
                    count+=import_snapshot(target,snapshot,sandbox)
                    cursor=max(int(row.get("sequence",0)) for row in rows)
                    if cursor<=after:break
                    after=cursor
                    if after>=snapshot.get("last_sequence",after):break
            current={key:max(0,int(stats.get(key,0) or 0))
                for key in ("dropped_records","export_failures","disk_errors")}
            delta={key:(value-baseline.get(key,0) if value>=baseline.get(key,0) else value)
                for key,value in current.items()}
            self._runtime_diagnostics[sandbox.id]=RuntimeDiagnosticState(instance_id,after,current)
            while len(self._runtime_diagnostics)>512:self._runtime_diagnostics.popitem(last=False)
            event("runtime.logs.collected",level=logging.WARNING if any(delta.values()) else logging.INFO,
                sandbox_id=sandbox.id,count=count,last_sequence=after,reason="runtime_turn_delta",
                dropped_count=delta["dropped_records"],export_failures=delta["export_failures"],
                disk_errors=delta["disk_errors"],last_export_http_status=stats.get("last_export_http_status"))
        except Exception as exc:
            if previous:self._runtime_diagnostics[sandbox.id]=previous
            event("runtime.logs.collection_failed",level=logging.WARNING,exc=exc,sandbox_id=sandbox.id)

    @observed("turn.process", new_trace=True)
    async def _process(self, turn_id: str) -> None:
        try:
            claimed=await self._claim_turn_safely(turn_id)
            turn=(await self._database_call(self.store.get_turn(turn_id))) if claimed else None
            thread=(await self._database_call(self.store.get_thread(turn.thread_id))) if turn else None
        except BaseException:
            try:
                generation=self.leases.get(turn_id)
                if generation is not None:
                    await self._release_turn_lease_safely(turn_id,generation)
            finally:self.tasks.pop(turn_id,None)
            raise
        if not claimed:
            self.tasks.pop(turn_id, None)
            return
        generation = claimed.recovery_generation
        if not turn or not thread:
            await self._release_turn_lease_safely(turn_id,generation)
            self.leases.pop(turn_id,None)
            self.tasks.pop(turn_id,None)
            return
        enrich(thread_id=claimed.thread_id,turn_id=turn_id,harness=claimed.harness,model=claimed.model,reasoning_effort=claimed.reasoning_effort,generation=generation)
        add_link(claimed.submit_traceparent);add_link(claimed.last_traceparent)
        event("turn.lease.claimed",generation=generation)
        self.leases[turn_id] = generation
        heartbeat = asyncio.create_task(self._heartbeat(turn_id, generation), name="turn-heartbeat-" + turn_id)
        self.heartbeats[turn_id] = heartbeat
        sandbox = None
        extra_sandboxes = []
        final_state = TurnState.FAILED
        error_code = "turn_failed"
        error_detail = "Turn failed before the Harness returned a result"
        abandoned = False
        lost_lease = False
        cleanup_pending = False
        result=None
        task_outcome=None
        execution_id=turn.runtime_execution_id or ''
        workspace_restore_confirmed=False
        project_file_preparation={"mode":"unknown"}
        try:
            async with self.thread_lock(thread.id):
                try:
                    await self.store.record_turn_trace(turn_id,carrier().get("traceparent", ""),self.instance_id,generation)
                except Exception as exc:
                    event("turn.trace.persist_failed",level=logging.WARNING,exc=exc)
                control = await self.store.get_thread_control(thread.id)
                workspace=await self._workspace_mount(thread.owner_id)
                recovery_workspace=await self._workspace_mount(thread.owner_id,
                    include_degraded=True)
                participant = (await self.store.get_pause_participant(thread.id,
                    "primary_harness", turn.id, control.generation)
                    if control.state.value == "PAUSING" else None)
                if participant and participant.state.value == "REQUESTED":
                    matches = await self._turn_inventory(turn)
                    ready = [value for value in matches if value.health_state == "ready"]
                    if ready:
                        sandbox = await self.pool.adopt(ready[0], thread_id=thread.id,
                            turn_id=turn.id,expected_profile=self._sandbox_profile_for_turn(turn),
                            ownership_owner_id=thread.owner_id,workspace=recovery_workspace)
                        self.active_sandboxes[turn.id] = sandbox
                        extra_sandboxes = [value for value in matches if value.id != sandbox.id]
                    else:
                        extra_sandboxes = matches
                    raise asyncio.CancelledError()
                if turn.cancel_requested:
                    matches = await self._turn_inventory(turn)
                    ready = [value for value in matches if value.health_state == "ready"]
                    if ready:
                        sandbox = await self.pool.adopt(ready[0], thread_id=thread.id,
                            turn_id=turn.id,expected_profile=self._sandbox_profile_for_turn(turn),
                            ownership_owner_id=thread.owner_id,workspace=recovery_workspace)
                        self.active_sandboxes[turn.id] = sandbox
                        extra_sandboxes = [value for value in matches if value.id != sandbox.id]
                    else:
                        extra_sandboxes = matches
                    raise asyncio.CancelledError()
                recovering = turn.state in {
                    TurnState.RUNNING, TurnState.AWAITING_USER, TurnState.DRAINING_INPUTS, TurnState.CHECKPOINTING,
                } and bool(turn.runtime_execution_id)
                recovered_result = None
                if recovering:
                    matches=[];candidates=[];durable_missing=not bool(turn.sandbox_id)
                    if turn.sandbox_id:
                        try:durable=await self.pool.backend.get(self._turn_handle(turn))
                        except SandboxNotFound:durable_missing=True
                        else:
                            if durable.health_state=="ready":
                                status=await self.runtime.execution_status(
                                    durable,turn.runtime_execution_id)
                                if status is not None:candidates.append((durable,status))
                    if durable_missing:
                        matches=[]
                    if not candidates:
                        raise RuntimeError("recoverable_sandbox_not_found")
                    selected,status = candidates[0]
                    for duplicate in matches:
                        if duplicate.id != selected.id:
                                await self.pool.retire(duplicate,turn_lease=(turn.id,self.instance_id,
                                    generation))
                    sandbox = await self.pool.adopt(selected,thread_id=thread.id,turn_id=turn.id,
                        expected_profile=self._sandbox_profile_for_turn(turn),
                        ownership_owner_id=thread.owner_id,workspace=recovery_workspace)
                    workspace=self._sandbox_workspace(sandbox,recovery_workspace)
                    workspace_restore_confirmed=True
                    self.active_sandboxes[turn.id] = sandbox
                    if self._projectfs_capable():
                        projectfs_status=await self.runtime.projectfs_status(sandbox)
                        project_file_preparation={"mode":(
                            "lazy" if projectfs_status.get("active") else "eager")}
                    else:project_file_preparation={"mode":"eager"}
                    if status.get("state") == "completed" and turn.runtime_sequence >= int(status.get("last_sequence") or 0):
                        recovered_result = RuntimeResult.model_validate({
                            **(status.get("result") or {}),
                            "runtime_sequence": int(status.get("last_sequence") or 0),
                        })
                    else:
                        recovered_result=await self._consume_runtime_stream(
                            self.runtime.resume(sandbox,turn.runtime_execution_id,
                                turn.runtime_sequence),thread_id=thread.id,turn_id=turn.id,
                            execution_id=turn.runtime_execution_id,sandbox=sandbox)
                        if recovered_result is None:
                            raise RuntimeError("Runtime recovery stream ended without a result")
                else:
                    if turn.state==TurnState.QUEUED:
                        business_metric('updream.turn.queue.duration',
                            max(0,(now()-utc_datetime(turn.created_at)).total_seconds()*1000),
                            outcome='started')
                    if turn.state != TurnState.RESTORING:
                        await self._state(turn.id, TurnState.RESTORING)
                    sandbox = await self._acquire_for_turn(thread,turn,workspace)
                    workspace=self._sandbox_workspace(sandbox,workspace)
                    optional_skills = self.reference_switch.grant(
                        thread.owner_id, turn.runtime_code_bundle_digest, turn.runtime_bundle_digest,
                        restricted=turn.network_access != "public")
                    token, claims = self.codec.issue(
                        thread_id=thread.id,
                        turn_id=turn.id,
                        sandbox_id=sandbox.id,
                        harness=turn.harness,
                        model=turn.model,
                        routes=[*ROUTES[turn.harness],"/v1/telemetry",
                            *(self.reference_switch.routes(thread.owner_id) if optional_skills else ()),
                            *(["/v1/project-files"] if self._projectfs_capable() else [])],
                        network_access=turn.network_access,
                        ttl_seconds=self.settings.capability_ttl_seconds,
                        max_requests=self.settings.capability_request_limit,
                        max_public_requests=self.settings.capability_public_request_limit,
                        token_budget=self.settings.model_token_budget,
                    )
                    await self.store.set_turn_capability(
                        turn.id, claims.nonce, self.instance_id, generation,
                    )
                    await self._state(turn.id, TurnState.STARTING, sandbox_id=sandbox.id,
                        sandbox_handle_json=self._handle_json(sandbox))
                    await self._environment_phase(turn.id,"configuring_runtime")
                    route=self.pool.backend.runtime_route(sandbox)
                    primary_skills = sorted(skill.id for skill in self.catalog.profile_resolver.skills.values()
                        if turn.harness.value in skill.supported_harnesses) if self.catalog.profile_resolver else []
                    await self.runtime.inject(
                        sandbox,
                        capability_token=token,
                        gateway_url=route.gateway_url,
                        proxy_url=route.proxy_url,
                        harness=turn.harness.value,
                        model=turn.model,
                        model_start_timeout_seconds=self.settings.runtime_model_start_timeout_seconds,
                        event_idle_timeout_seconds=self.settings.runtime_event_idle_timeout_seconds,
                        defer_skill_install=bool(thread.checkpoint_ref and not sandbox.reused),
                        runtime_bundle_digest=turn.runtime_bundle_digest or self.settings.runtime_bundle_digest,
                        runtime_code_bundle_digest=(turn.runtime_code_bundle_digest
                            or self.settings.runtime_code_bundle_digest),
                        runtime_profile_id="primary-full-cpu", skill_ids=sorted([*primary_skills, *optional_skills]),
                        task_mode=turn.task_mode,
                        telemetry_metrics_enabled=self.settings.runtime_metrics_enabled,
                        stderr_log_max_bytes=getattr(self.settings,'runtime_stderr_log_max_bytes',1024),
                        persistent_workspace=workspace,
                        persistent_workspace_superseded_generations=(
                            self.workspace_policy.gc.superseded_generations
                            if self.workspace_policy else 2),
                        skill_digests={identity:self.catalog.profile_resolver.skills[identity].digest
                            for identity in primary_skills} | optional_skills,
                    )
                    await self._configure_user_skills(sandbox,turn)
                    if thread.checkpoint_ref and not sandbox.reused:
                        archive_size = await asyncio.to_thread(self.objects.size,
                            thread.checkpoint_ref, maximum=self.settings.max_checkpoint_bytes)
                        await self._environment_phase(turn.id,"restoring_checkpoint",
                            bytes_total=archive_size)
                        try:
                            accelerated=False
                            try:
                                accelerated=await self.runtime.restore_persistent_checkpoint(
                                    sandbox,thread.checkpoint_ref,archive_size)
                            except Exception as exc:
                                event('persistent_workspace.restore_failed',level=logging.WARNING,
                                    thread_id=thread.id,turn_id=turn.id,exc=exc)
                            if accelerated:
                                event('persistent_workspace.checkpoint_restored',
                                    thread_id=thread.id,turn_id=turn.id,
                                    bytes=archive_size,outcome='success')
                            if not accelerated:
                                await self.runtime.restore(sandbox, object_chunks(self.objects,
                                    thread.checkpoint_ref, maximum=self.settings.max_checkpoint_bytes),
                                    size=archive_size)
                        except httpx.HTTPError as exc:
                            failure=checkpoint_restore_error(exc)
                            if failure.error_code=='checkpoint_restore_failed':
                                fallback=await self.store.rollback_checkpoint_version(
                                    thread.id,thread.checkpoint_ref,failure.error_code,
                                    source_turn_id=turn.id,lease_owner=self.instance_id,
                                    recovery_generation=generation)
                                if fallback:
                                    await self.store.append_event(turn.id,EventKind.WARNING,{
                                        'code':'checkpoint_version_rolled_back',
                                        'detail':'最新工作区版本不可恢复，已回退到上一验证版本。'},
                                        lease_owner=self.instance_id,
                                        recovery_generation=generation)
                                    raise CheckpointRollbackRequired(
                                        'Checkpoint rollback completed before Harness input') from exc
                            raise failure from exc
                    workspace_restore_confirmed=True
                    await self._collect_projectfs_publishes(sandbox,thread.id,turn.id,seal=False)
                    await self._register_project_attachments(thread.id, turn.id, turn.attachments)
                    project_files = await self.store.freeze_turn_project_files(turn.id, thread.id,
                        lease_owner=self.instance_id, recovery_generation=generation)
                    project_file_preparation=await self._prepare_turn_project_files(
                        sandbox,project_files,turn_id=turn.id,generation=generation)
                    await self._materialize_attachments(sandbox,turn.attachments,turn.id)
                    self.reference_switch.grant(thread.owner_id, turn.runtime_code_bundle_digest,
                                                turn.runtime_bundle_digest, restricted=turn.network_access != "public")
                    await self._environment_phase(turn.id,"starting_harness")
                    await self._state(turn.id, TurnState.RUNNING, sandbox_id=sandbox.id,
                        sandbox_handle_json=self._handle_json(sandbox))
                enrich(sandbox_id=sandbox.id,image_digest=sandbox.image.rsplit("@",1)[-1])
                self.active_sandboxes[turn.id] = sandbox
                message = turn.runtime_message or turn.message
                attachments, native_thread_id = turn.attachments, thread.native_thread_id
                content=self.reference_switch.reference_content_digest
                if (content and not turn.runtime_execution_id and native_thread_id and thread.checkpoint_ref
                        and turn.runtime_bundle_digest!=content
                        and await self.store.checkpoint_used_content(thread.id,thread.owner_id,
                            thread.checkpoint_ref,native_thread_id,content)):
                    # Keep the restored files and public transcript. Do not send old tool history
                    # into a newly started, unprivileged process.
                    native_thread_id=""
                    await self.store.append_event(turn.id,EventKind.WARNING,{
                        "code":"native_context_changed",
                        "text":"运行环境已改变，本轮使用新的模型会话，保留聊天记录和项目文件。"},
                        lease_owner=self.instance_id,recovery_generation=generation)
                execution_id = turn.runtime_execution_id
                result, current_input_id = None, None
                while True:
                    if recovered_result is not None:
                        result, recovered_result = recovered_result, None
                    else:
                        result = None
                        input_id = current_input_id or turn.id
                        execution_id = turn.id + ":" + input_id
                        await self.store.start_runtime_execution(
                            turn.id, execution_id, self.instance_id, generation, input_id=input_id,
                        )
                        options={}
                        if not current_input_id and not turn.internal and not turn.task_mode:
                            if await self.store.needs_thread_title(thread.id):
                                options["request_title"]=True
                        result=await self._consume_runtime_stream(self.runtime.run(sandbox,
                            message=message,attachments=attachments,native_thread_id=native_thread_id,
                            reasoning_effort=turn.reasoning_effort,execution_id=execution_id,
                            input_id=input_id,after_sequence=0,**options),thread_id=thread.id,
                            turn_id=turn.id,execution_id=execution_id,sandbox=sandbox)
                    if result is None:
                        raise RuntimeStreamInterrupted("Runtime stream ended without a result")
                    if result.status in ("completed", "waiting_user"):
                        async with self.input_lock(turn.id):
                            await self._state(turn.id, TurnState.DRAINING_INPUTS, sandbox_id=sandbox.id)
                    if current_input_id:
                        await self.store.set_input_status(current_input_id,
                            "applied" if result.status in ("completed","waiting_user")
                                or current_input_id in result.input_ids else "unknown",
                            execution_id=execution_id, lease_owner=self.instance_id,
                            recovery_generation=generation)
                    for input_id in result.input_ids:
                        if input_id.startswith("group-result-") and result.status in ("completed","waiting_user"):
                            await self.store.finish_live_job_notice(turn.id,execution_id,self.instance_id,
                                generation,input_id.removeprefix("group-result-"))
                        elif input_id!=turn.id:
                            await self.store.set_input_status(input_id,
                                "applied",
                                execution_id=execution_id, lease_owner=self.instance_id,
                                recovery_generation=generation)
                    if result.status not in ("completed", "waiting_user"):
                        break
                    native_thread_id = result.native_thread_id or native_thread_id
                    pending = await self.store.next_pending_input(turn.id)
                    if not pending:
                        break
                    try:
                        await self.store.complete_agent_item(turn.id, "completed")
                        project_files = await self._register_project_attachments(
                            thread.id, turn.id, pending.attachments,
                        )
                        if project_file_preparation.get("mode")!="lazy":
                            await self._materialize_project_files(sandbox, project_files)
                        await self._materialize_attachments(sandbox, pending.attachments)
                        message, attachments = pending.message, pending.attachments
                        current_input_id = pending.id
                        await self._state(turn.id, TurnState.RUNNING, sandbox_id=sandbox.id)
                    except Exception:
                        await self.store.set_input_status(pending.id, "failed",
                            lease_owner=self.instance_id, recovery_generation=generation)
                        raise
                if result.status in ("completed", "waiting_user"):
                    await self._state(turn.id, TurnState.CHECKPOINTING, sandbox_id=sandbox.id)
                    await self._save_workspace(sandbox, thread.id, turn.id, result.native_thread_id)
                    if turn.task_mode:
                        task_outcome=await self.store.settle_internal_task_turn(turn.id,
                            result.task_decision,result.task_decision_payload,
                            continuation_limit=self.settings.internal_task_auto_continuation_limit)
                    elif missing_skills:=await self.store.required_user_skills_missing(turn.id):
                        task_outcome={"outcome":"required_skill_failure","missing":missing_skills}
                    if task_outcome and task_outcome["outcome"]=="required_skill_failure":
                        final_state=TurnState.FAILED;error_code="required_user_skill_not_used"
                        error_detail=("Required private Skills were not activated: "+
                            ", ".join(task_outcome["missing"]))
                    elif task_outcome and task_outcome["outcome"]=="action_required":
                        final_state=TurnState.WAITING_USER;error_code=error_detail=""
                    elif task_outcome and task_outcome["outcome"]=="fail":
                        final_state=TurnState.FAILED
                        reason=str(task_outcome["receipt"].get("reason") or "task_failed")
                        error_code=("task_auto_continuation_limit" if
                            reason=="task_auto_continuation_limit" else
                            "task_agent_reported_failure")
                        error_detail=reason
                    else:
                        final_state = (TurnState.COMPLETED if result.status == "completed"
                            else TurnState.WAITING_USER)
                        error_code = "";error_detail = ""
                elif result.status == "cancelled":
                    final_state = TurnState.CANCELLED
                    error_code = "cancelled"
                    error_detail = result.error_detail
                else:
                    final_state = TurnState.FAILED
                    error_code = result.error_code or "harness_failed"
                    error_detail = result.error_detail
                    native_code = error_code
                    error_code,error_detail=await reconcile_native_model_error(
                        self.store,turn.id,error_code,error_detail)
                    if native_code != error_code:
                        # Both values are allowlisted by reconcile_native_model_error.
                        # The original gateway receipt retains request ID, status and timing.
                        error_detail = json.dumps({"origin":"gateway", "code":error_code,
                            "native_code":native_code, "phase":TURN_FAILURES[error_code][0]},
                            separators=(",",":"))
                    checkpoint_rolled_back=False
                    if (error_code=='native_session_unavailable'
                            and turn.id not in result.input_ids and thread.checkpoint_ref):
                        fallback=await self.store.rollback_checkpoint_version(
                            thread.id,thread.checkpoint_ref,error_code,
                            source_turn_id=turn.id,lease_owner=self.instance_id,
                            recovery_generation=generation)
                        if fallback:
                            checkpoint_rolled_back=True
                            error_code='checkpoint_version_rolled_back'
                            error_detail=('The latest native session was unavailable; the Thread '
                                'checkpoint was rolled back before input acceptance')
                            await self.store.append_event(turn.id,EventKind.WARNING,{
                                'code':error_code,
                                'detail':'最新会话版本不可恢复，已回退到上一验证版本。'},
                                lease_owner=self.instance_id,
                                recovery_generation=generation)
                    # Preserve inspectable work even if the next model request failed.
                    # A failed Turn remains failed; partial artifacts are labelled as such.
                    if not checkpoint_rolled_back:
                        try:
                            await self._state(turn.id, TurnState.CHECKPOINTING, sandbox_id=sandbox.id)
                            await self._save_workspace(sandbox, thread.id, turn.id,
                                result.native_thread_id or native_thread_id, partial=True)
                        except Exception:
                            logger.exception("Failed to preserve partial workspace turn=%s", turn.id)
                            await self.store.append_event(turn.id, EventKind.WARNING,
                                {"code": "partial_workspace_save_failed", "detail": "本轮中间文件未能完整保存。"})
        except asyncio.CancelledError:
            self.cancellation_handlers.add(turn_id)
            if self.closing:
                enrich(outcome="abandoned")
                event("turn.processing.abandoned",turn_id=turn.id,reason="broker_shutdown")
                abandoned = True
                return
            lost_lease = not await self.store.owns_turn_lease(turn.id, self.instance_id, generation)
            control = await self.store.get_thread_control(thread.id)
            participant = (await self.store.get_pause_participant(thread.id,
                "primary_harness", turn.id, control.generation)
                if control.state.value == "PAUSING" else None)
            if participant and participant.state.value == "REQUESTED" and not lost_lease:
                checkpoint_ref = ""
                native_thread_id = thread.native_thread_id
                pause_error = ""
                try:
                    if not sandbox or lost_lease:
                        raise RuntimeError("pause_sandbox_unavailable")
                    stopped = await self.runtime.cancel(sandbox)
                    native_thread_id = str(stopped.get("native_thread_id") or native_thread_id)
                    checkpoint_ref = await self._save_workspace(sandbox, thread.id, turn.id,
                        native_thread_id, partial=True)
                except Exception as exc:
                    pause_error = type(exc).__name__ + ": " + str(exc)
                await self.store.complete_pause_participant(thread.id, control.generation,
                    "primary_harness", turn.id, checkpoint_ref=checkpoint_ref,
                    native_thread_id=native_thread_id,
                    external_execution_id=turn.runtime_execution_id,
                    detail={"error": pause_error} if pause_error else {}, failed=bool(pause_error),
                    turn_lease_owner=self.instance_id,turn_lease_generation=generation)
                final_state = TurnState.PAUSED
                error_code = "pause_degraded" if pause_error else "paused"
                error_detail = ("Paused at the last durable checkpoint: " + pause_error
                    if pause_error else "Turn paused with a durable checkpoint")
            else:
                final_state = TurnState.CANCELLED
                error_code = "cancelled"
                error_detail = "Turn was cancelled"
                if sandbox and not lost_lease:
                    try:
                        await self.runtime.cancel(sandbox)
                    except Exception as cancel_error:
                        event("turn.runtime.cancel_unconfirmed",level=logging.WARNING,exc=cancel_error,
                            turn_id=turn.id,execution_id=turn.runtime_execution_id)
        except Exception as exc:
            allocation_wait=(isinstance(exc,SandboxCreateOutcomeUnknown) or
                isinstance(exc,RuntimeError) and str(exc)=="sandbox_creation_requires_reconciliation")
            if allocation_wait and not turn.runtime_execution_id:
                abandoned=True
                event("turn.sandbox.reconciliation_wait",level=logging.WARNING,turn_id=turn.id,
                    generation=generation,error_code="sandbox_creation_outcome_unknown")
            else:
                error_code = turn_exception_code(exc)
                error_detail = str(exc)
                event("turn.execution.failed",level=logging.ERROR,exc=exc,turn_id=turn.id,
                    error_code=error_code,execution_id=turn.runtime_execution_id)
                if sandbox and not lost_lease and workspace_restore_confirmed:
                    try:
                        await self._state(turn.id, TurnState.CHECKPOINTING, sandbox_id=sandbox.id)
                        await self._save_workspace(sandbox, thread.id, turn.id,
                            thread.native_thread_id, partial=True)
                    except Exception as save_error:
                        event("workspace.partial_save.failed",level=logging.WARNING,exc=save_error,
                            turn_id=turn.id,sandbox_id=sandbox.id)
                        try:
                            await self.store.append_event(turn.id, EventKind.WARNING,
                                {"code": "partial_workspace_save_failed",
                                 "detail": "本轮中间文件未能完整保存。"},
                                lease_owner=self.instance_id, recovery_generation=generation)
                        except RuntimeError as fence_error:
                            if str(fence_error) == "stale_turn_lease":
                                lost_lease = True
                            else:
                                raise
                elif sandbox and not lost_lease:
                    event("workspace.partial_save.skipped",level=logging.WARNING,
                        turn_id=turn.id,sandbox_id=sandbox.id,
                        reason="workspace_restore_unconfirmed")
                # Keep diagnostics on the private row. Only publish the committed final failure.
        finally:
            try:
                if abandoned:
                    await self._release_turn_lease_safely(turn_id,generation)
                    self.leases.pop(turn_id, None)
                    self.tasks.pop(turn.id, None)
                    return
                try:
                    if final_state == TurnState.FAILED and error_code in {"other","harness_failed","RuntimeError"}:
                        error_code, _ = public_failure(error_code, error_detail)
                    cleaning = await self.store.begin_turn_cleanup(turn.id, final_state, error_code=error_code,
                        error_detail=error_detail, owner=self.instance_id, generation=generation)
                    if sandbox is None and not lost_lease and not turn.runtime_execution_id and self.pool.ownership:
                        await self.pool.ownership.abandon_unstarted_binding(
                            thread.owner_id,thread.id,turn.id,self.instance_id,generation)
                    lock=self._provider_renew_locks.setdefault(turn.id,asyncio.Lock())
                    async with lock:
                        self._provider_renew_stopped.add(turn.id)
                    final_state = TurnState(cleaning.pending_final_state)
                    error_code, error_detail = cleaning.error_code, cleaning.error_detail
                    await self.store.fail_unapplied_inputs(turn.id,
                        lease_owner=self.instance_id, recovery_generation=generation)
                    await self.store.complete_agent_item(turn.id,
                        "completed" if final_state in {TurnState.COMPLETED, TurnState.WAITING_USER} else "interrupted",
                        lease_owner=self.instance_id, recovery_generation=generation)
                    if (sandbox and result is not None and result.runtime_sequence
                            and execution_id):
                        try:await self.runtime.acknowledge_execution(
                            sandbox,execution_id,result.runtime_sequence)
                        except Exception as exc:
                            event('runtime.terminal_ack.failed',level=logging.WARNING,exc=exc,
                                turn_id=turn.id,execution_id=execution_id)
                    await self.store.append_event(turn.id, EventKind.STATE, {"state": TurnState.CLEANING.value},
                        lease_owner=self.instance_id, recovery_generation=generation)
                    if sandbox:
                        await self._collect_runtime_logs(sandbox)
                        revoked = False
                        capability_nonce = claims.nonce if 'claims' in locals() else turn.capability_nonce
                        if capability_nonce:
                            for attempt in range(3):
                                try:
                                    async with observed_async_client('sandbox-gateway',timeout=5, trust_env=False) as client:
                                        response = await client.post(
                                            self.settings.gateway_url.rstrip('/') + '/internal/revoke/' + capability_nonce,
                                            headers=self._revoke_headers(turn,sandbox.id),
                                        )
                                        response.raise_for_status()
                                    event("capability.revocation.confirmed",turn_id=turn.id,thread_id=turn.thread_id,sandbox_id=sandbox.id)
                                    revoked = True
                                    break
                                except Exception as exc:
                                    if attempt == 2:
                                        await self.store.append_event(turn.id, EventKind.WARNING, {
                                            "code": "capability_revoke_failed",
                                            "detail": type(exc).__name__,
                                            "action": "delete_sandbox",
                                        }, lease_owner=self.instance_id, recovery_generation=generation)
                                    else:
                                        await asyncio.sleep(0.2 * (attempt + 1))
                        keep_attached = (
                            revoked
                            and final_state in {TurnState.COMPLETED, TurnState.WAITING_USER}
                            and sandbox_duration(self.settings,self.pool.backend.provider,
                                "session_keepalive_seconds") > 0
                        )
                        for extra in extra_sandboxes:
                            await self.pool.retire(extra)
                        await self.pool.release(sandbox, keep_attached=keep_attached,
                            keepalive_seconds=sandbox_duration(self.settings,
                                self.pool.backend.provider,"session_keepalive_seconds"))
                except Exception as exc:
                    if isinstance(exc, RuntimeError) and str(exc) == "stale_turn_lease":
                        lost_lease = True
                    else:
                        cleanup_pending = True
                        event("turn.cleanup.pending",level=logging.WARNING,exc=exc,
                            turn_id=turn.id,final_state=final_state.value)
                        try:
                            await self.store.append_event(turn.id, EventKind.WARNING, {
                                "code": "cleanup_pending",
                                "detail": "执行结果已确定，环境清理仍在后台重试。",
                            }, lease_owner=self.instance_id, recovery_generation=generation)
                        except RuntimeError as fence_error:
                            if str(fence_error) != "stale_turn_lease":
                                raise
                            lost_lease = True
                finally:
                    if lost_lease:
                        if sandbox:
                            await self.pool.detach(sandbox)
                        self.active_sandboxes.pop(turn.id, None)
                        self.leases.pop(turn.id, None)
                        self.tasks.pop(turn.id, None)
                        return
                    if cleanup_pending:
                        self.active_sandboxes.pop(turn.id, None)
                        await self._release_turn_lease_safely(turn.id,generation)
                        self.leases.pop(turn.id, None)
                        self.tasks.pop(turn.id, None)
                        return
                    if final_state == TurnState.FAILED:
                        payload = public_error_event(turn.id, error_code)
                        item = await self.store.append_item(thread.id, turn.id, ItemType.ERROR, status="failed",
                            summary=payload["detail"], payload=payload,
                            lease_owner=self.instance_id, recovery_generation=generation)
                        await self.store.append_event(turn.id, EventKind.ERROR,
                            payload, item_id=item.id,
                            lease_owner=self.instance_id, recovery_generation=generation)
                    await self._state(turn.id, final_state, sandbox_id=sandbox.id if sandbox else "", error_code=error_code, error_detail=error_detail)
                    self.active_sandboxes.pop(turn.id, None)
                    await self._advance_thread_queue(turn.thread_id, turn.id)
                    await self._release_turn_lease_safely(turn.id,generation)
                    self.leases.pop(turn.id, None)
                    self.tasks.pop(turn.id, None)
            finally:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
                self.heartbeats.pop(turn_id, None)
                self._provider_renew_locks.pop(turn_id,None)
                self._provider_renew_stopped.discard(turn_id)
                self.cancellation_handlers.discard(turn_id)
                self.active_sandboxes.pop(turn_id, None)
                self.leases.pop(turn_id, None)
                self.tasks.pop(turn_id, None)
