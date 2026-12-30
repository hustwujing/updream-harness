from __future__ import annotations

from sandbox_harness.common.observability.observability import (observed, event, enrich, carrier, add_link, telemetry, business_metric)

import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
import logging
import time
from typing import Awaitable,Callable

from sandbox_harness.common.contracts.domain import (Harness, identifier)
from sandbox_harness.common.contracts.persistent_workspace import (PersistentWorkspaceMount)
from sandbox_harness.common.sandbox.sandbox import (Sandbox, SandboxBackend, SandboxNotFound, SandboxProfileUnavailable)
from sandbox_harness.common.contracts.sandbox_contracts import (SandboxCreateOutcomeUnknown, SandboxCreateRequest, SandboxCapacityUnavailable, SandboxHandle, SandboxProfile, SandboxProviderUnavailable, SandboxScope, SandboxState)
from sandbox_harness.common.sandbox.sandbox_factory import (SandboxProfileResolver)
from sandbox_harness.common.sandbox.allocation_identity import (decode_request)
from sandbox_harness.common.sandbox.renewal import SandboxRenewal


logger = logging.getLogger(__name__)


class SandboxPool:
    def __init__(self, backend: SandboxBackend, images: dict[Harness, str], targets: dict[Harness, int], *,
                 max_sandboxes: int | None = None, profile_resolver:SandboxProfileResolver|None=None,
                 ttl_seconds:int=3600, ownership=None, provision_ttl_seconds:int|None=None,
                 renew_before_expiry_seconds:int|None=None,
                 cleanup_retry_seconds:float=1):
        self.backend = backend
        self.images = images
        self.targets = targets
        self.max_sandboxes = max_sandboxes or sum(targets.values()) + 32
        self.profile_resolver=profile_resolver or SandboxProfileResolver(provider=backend.provider,
            runtime_contract="sandbox-harness-runtime/v1",runtime_bundle_digest="legacy",
            runtime_code_bundle_digest="legacy")
        self.ttl_seconds=ttl_seconds
        self.provision_ttl_seconds=(min(ttl_seconds, provision_ttl_seconds)
            if ownership and provision_ttl_seconds else ttl_seconds)
        self.renew_before_expiry_seconds=(renew_before_expiry_seconds
            if renew_before_expiry_seconds is not None else max(2,ttl_seconds//2))
        self.ownership=ownership
        self.cleanup_retry_seconds=max(.1,float(cleanup_retry_seconds))
        # Only callers with a durable, lease-fenced cleanup owner opt in.
        self._pending_allocations:dict[tuple[str,str],tuple[str,SandboxProfile]]={}
        self._retained_allocations:dict[tuple[str,str],str]={}
        self._capacity_debt=0
        user_capacity = self.max_sandboxes - sum(targets.values())
        if user_capacity < 1:
            raise ValueError("Sandbox maximum must leave at least one user slot")
        self._user_slots = asyncio.Semaphore(user_capacity)
        self._capacity_changed = asyncio.Event()
        self._warm: dict[Harness, list[Sandbox]] = defaultdict(list)
        self._attached: dict[str, Sandbox] = {}
        self._expiry: dict[str, asyncio.Task] = {}
        self._idle_since: dict[str, float] = {}
        self._creating: dict[Harness, int] = defaultdict(int)
        self._refill: set[asyncio.Task] = set()
        self._closed = False
        self._retiring: dict[tuple[str,str], tuple[Sandbox, bool]] = {}
        self._deleting: set[tuple[str,str]] = set()
        self._lock = asyncio.Lock()
        self._thread_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._thread_lock_users: dict[str, int] = defaultdict(int)
        self._thread_lock_guard = asyncio.Lock()

    @asynccontextmanager
    async def _thread_lock(self, thread_id: str):
        async with self._thread_lock_guard:
            lock = self._thread_locks[thread_id]
            self._thread_lock_users[thread_id] += 1
        try:
            async with lock:
                yield
        finally:
            async with self._thread_lock_guard:
                self._thread_lock_users[thread_id] -= 1
                if self._thread_lock_users[thread_id] == 0:
                    self._thread_lock_users.pop(thread_id, None)
                    self._thread_locks.pop(thread_id, None)

    async def fill(self) -> None:
        await asyncio.gather(*(self._fill_harness(harness) for harness in self.targets))

    async def managed_sandbox_ids(self) -> set[str]:
        async with self._lock:
            return {sandbox.id for sandbox,_ in self._retiring.values()} | {
            sandbox.id for sandbox in self._attached.values()} | {
            sandbox.id for rows in self._warm.values() for sandbox in rows
            }

    @staticmethod
    def sandbox_key(sandbox:Sandbox)->tuple[str,str]:
        return sandbox.handle.provider,sandbox.handle.sandbox_id

    @staticmethod
    def _restore_reconciled_identity(sandbox:Sandbox,
                                     request:SandboxCreateRequest)->Sandbox:
        handle=sandbox.handle
        if (sandbox.id!=handle.sandbox_id or handle.provider!=request.profile.provider
                or handle.allocation_id!=request.allocation_id
                or handle.profile_key!=request.profile.compatibility_key
                or sandbox.profile.provider_ref!=request.profile.provider_ref):
            raise SandboxProfileUnavailable(
                'Reconciled sandbox conflicts with durable creation intent',
                provider=request.profile.provider)
        sandbox.harness=request.harness;sandbox.profile=request.profile
        sandbox.handle=SandboxHandle(provider=handle.provider,sandbox_id=handle.sandbox_id,
            allocation_id=request.allocation_id,
            profile_key=request.profile.compatibility_key,
            revision=request.profile.revision)
        return sandbox

    async def managed_sandbox_keys(self)->set[tuple[str,str]]:
        async with self._lock:
            return set(self._retiring) | {self.sandbox_key(value) for value in self._attached.values()} | {
                self.sandbox_key(value) for rows in self._warm.values() for value in rows}

    async def list_owned(self)->list[Sandbox]:
        return await self.backend.list_owned(SandboxScope(self.backend.namespace))

    async def reconcile_create(self,allocation_id:str)->Sandbox|None:
        return await self.backend.reconcile_create(
            SandboxScope(self.backend.namespace),allocation_id)

    async def owns_allocation(self,provider:str,allocation_id:str)->bool:
        async with self._lock:
            return ((provider,allocation_id) in self._pending_allocations
                or (provider,allocation_id) in self._retained_allocations or any(
                value.handle.provider==provider and value.handle.allocation_id==allocation_id
                for value in self._attached.values()))

    async def restore_allocation_capacity(self,allocations)->None:
        """Restore durable Job ownership before admitting work after process loss."""
        if self.ownership:
            # Core ownership is shared by API and PlatformWorker. Charging the
            # same rows into both local semaphores permanently hides releases
            # made by the other process; begin_create enforces shared capacity.
            return
        async with self._lock:
            if self._closed:raise RuntimeError('sandbox_pool_closed')
            for value in allocations:
                key=(value['provider'],value['allocation_id']);profile_key=value['profile_key']
                existing=self._retained_allocations.get(key)
                if existing:
                    if existing!=profile_key:raise RuntimeError('sandbox_allocation_profile_conflict')
                    continue
                if key in self._pending_allocations or any(
                        (sandbox.handle.provider,sandbox.handle.allocation_id)==key
                        for sandbox in [*self._attached.values(),
                            *(sandbox for sandbox,_ in self._retiring.values())]):continue
                self._retained_allocations[key]=profile_key
                if self._user_slots.locked():self._capacity_debt+=1
                else:await self._user_slots.acquire()

    async def reconcile_restored_capacity(self,load_capacity):
        """Forget only untouched startup reservations retired by a peer worker."""
        async with self._lock:
            restored=dict(self._retained_allocations)
        if not restored:return
        current={(row['provider'],row['allocation_id']) for row in await load_capacity()}
        async with self._lock:
            for key in restored.keys()-current:
                if self._retained_allocations.get(key)==restored[key]:
                    del self._retained_allocations[key]
                    self._release_user_slot()
                    self._capacity_changed.set()

    def _release_user_slot(self):
        # A reduced configured limit cannot discard existing durable ownership.
        if self._capacity_debt:self._capacity_debt-=1
        else:self._user_slots.release()
        self._capacity_changed.set()

    async def retirement_pending(self,sandbox:Sandbox)->bool:
        async with self._lock:return self.sandbox_key(sandbox) in self._retiring

    async def _create_for_owner(self,request:SandboxCreateRequest,thread_id:str,
                                retain_unresolved:bool,before_create=None,create=None,
                                ownership_owner_id:str="",wait_for_capacity:bool=True)->Sandbox:
        key=(request.profile.provider,request.allocation_id)
        identity = ""
        if self.ownership:
            if not ownership_owner_id:
                raise ValueError("sandbox_ownership_owner_required")
            capacity_limit=self.max_sandboxes-sum(self.targets.values())
            wait_started=None
            while True:
                try:
                    identity = await self.ownership.begin_create(ownership_owner_id, thread_id,
                        request,capacity_limit=capacity_limit)
                    if wait_started is not None:
                        waited=(time.monotonic()-wait_started)*1000
                        event("sandbox.capacity.resumed",thread_id=thread_id,
                            allocation_id=request.allocation_id,provider=request.profile.provider,
                            duration_ms=round(waited,3))
                        business_metric('updream.sandbox.capacity_wait.duration',waited,
                            provider=request.profile.provider,outcome='resumed')
                    break
                except RuntimeError as exc:
                    if str(exc)!="sandbox_ownership_capacity_wait":raise
                    if not wait_for_capacity:
                        raise SandboxCapacityUnavailable(
                            "No database sandbox capacity",provider=request.profile.provider) from exc
                    if wait_started is None:
                        wait_started=time.monotonic()
                        event("sandbox.capacity.wait",level=30,thread_id=thread_id,
                            allocation_id=request.allocation_id,provider=request.profile.provider,
                            capacity_limit=capacity_limit)
                    await asyncio.sleep(.25)
            async with self._lock:
                self._pending_allocations[key]=(thread_id,request.profile)
        if before_create:
            try:
                await before_create(request)
            except BaseException:
                if identity:
                    await self.ownership.reject_unstarted_create(identity)
                async with self._lock:
                    self._pending_allocations.pop(key,None)
                raise
        if retain_unresolved:
            async with self._lock:
                self._pending_allocations[key]=(thread_id,request.profile)
        try:
            sandbox = await (create(request) if create else self.backend.create(request))
        except (SandboxCreateOutcomeUnknown,asyncio.CancelledError) as exc:
            if identity:
                await self.ownership.note_create_uncertain(identity,exc)
            raise
        except BaseException as exc:
            if identity and not getattr(exc,'retain_allocation',False):
                await self.ownership.reject_unstarted_create(identity)
                async with self._lock:self._pending_allocations.pop(key,None)
            if retain_unresolved and not self.ownership and not getattr(exc,'retain_allocation',False):
                async with self._lock:self._pending_allocations.pop(key,None)
            raise

        # A successful provider response must never take the unstarted rejection
        # path if persisting its handle fails. Keep the original intent fenced.
        if identity:
            await self.ownership.record_handle(identity, sandbox.handle)
        return sandbox

    async def release_absent_allocation(self,provider:str,allocation_id:str)->None:
        """Release a pending slot only after its durable owner proves absence."""
        async with self._lock:
            key=(provider,allocation_id)
            if any(value.handle.provider==provider and value.handle.allocation_id==allocation_id
                    for value in self._attached.values()):
                raise RuntimeError('sandbox_allocation_is_attached')
            pending=self._pending_allocations.pop(key,None)
            retained=self._retained_allocations.pop(key,None)
            if pending is not None or retained is not None:self._release_user_slot()

    async def forget_absent_allocation(self, provider: str, allocation_id: str) -> None:
        """Evict local ownership only after the durable authority confirms absence.

        Used by lifecycle cleanup after its ABSENT commit. It performs no RPC;
        repeating it after reply/process loss does not release another slot.
        """
        expiries = []
        async with self._lock:
            key = (provider, allocation_id)
            charged = self._pending_allocations.pop(key, None) is not None
            charged = (self._retained_allocations.pop(key, None) is not None) or charged
            for thread_id, sandbox in list(self._attached.items()):
                if (sandbox.handle.provider, sandbox.handle.allocation_id) == key:
                    self._attached.pop(thread_id)
                    self._idle_since.pop(thread_id, None)
                    expiry = self._expiry.pop(thread_id, None)
                    if expiry:
                        expiries.append(expiry)
                    charged = True
            for retiring_key, (sandbox, user_slot) in list(self._retiring.items()):
                if (sandbox.handle.provider, sandbox.handle.allocation_id) == key:
                    self._retiring.pop(retiring_key)
                    charged = charged or user_slot
            if charged:
                self._release_user_slot()
            self._capacity_changed.set()
        tasks = [task for task in expiries if task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _reconcile_released_local(self) -> None:
        if not self.ownership:
            return
        async with self._lock:
            handles={value.handle for value in self._attached.values()}
            handles.update(value.handle for value,_ in self._retiring.values())
            keys=set(self._pending_allocations)
        keys.update((handle.provider,handle.allocation_id) for handle in handles)
        for provider,allocation_id in keys:
            identity=self.ownership.identity(provider,allocation_id)
            row=await self.ownership.get(identity)
            if row and row["state"]=="RELEASED":
                await self.forget_absent_allocation(provider,allocation_id)

    async def execution_available(self) -> bool:
        async with self._lock:
            values=list(self._attached.values())+[sandbox for rows in self._warm.values()
                for sandbox in rows]
        if not values and sum(self.targets.values())==0:return True
        available=False
        for sandbox in values:
            if sandbox.health_state != "ready":
                continue
            try:
                await asyncio.wait_for(self.backend.get(sandbox.handle),timeout=5)
                available=True
            except SandboxNotFound:
                try:await self.retire(sandbox)
                except Exception:pass
            except (asyncio.TimeoutError,Exception):
                continue
        return available

    async def retire(self, sandbox: Sandbox, *,
                     turn_lease: tuple[str,str,int] | None = None) -> None:
        key=self.sandbox_key(sandbox)
        expiry = None
        user_slot = False
        delete_owner = False
        async with self._lock:
            attached = next((thread_id for thread_id,value in self._attached.items()
                if self.sandbox_key(value)==key), None)
            if attached is not None:
                self._attached.pop(attached, None)
                self._idle_since.pop(attached, None)
                expiry = self._expiry.pop(attached, None)
                user_slot = True
            pending_key=(sandbox.handle.provider,sandbox.handle.allocation_id)
            pending=self._pending_allocations.get(pending_key)
            retained=self._retained_allocations.get(pending_key)
            if retained:
                if retained!=sandbox.compatibility_key:
                    raise SandboxProfileUnavailable('Retained allocation profile mismatch',provider=sandbox.handle.provider)
                self._retained_allocations.pop(pending_key);user_slot=True
            if pending:
                if pending[1].compatibility_key!=sandbox.compatibility_key:
                    raise SandboxProfileUnavailable('Pending allocation profile mismatch',
                        provider=sandbox.handle.provider)
                self._pending_allocations.pop(pending_key)
                user_slot=True
            for harness,rows in self._warm.items():
                self._warm[harness]=[value for value in rows if self.sandbox_key(value)!=key]
            existing = self._retiring.get(key)
            if existing:
                user_slot = user_slot or existing[1]
                sandbox = existing[0]
            self._retiring[key]=(sandbox,user_slot)
            if key not in self._deleting:
                self._deleting.add(key);delete_owner=True
        if expiry:
            expiry.cancel()
        if delete_owner:
            await self._perform_tracked_delete(sandbox,turn_lease=turn_lease)

    async def get_attached(self, thread_id: str) -> Sandbox | None:
        async with self._lock:
            return self._attached.get(thread_id)

    @observed("sandbox.delete_tracked")
    async def _delete_tracked(self, sandbox: Sandbox, *, user_slot: bool = True) -> None:
        key=self.sandbox_key(sandbox)
        delete_owner=False
        async with self._lock:
            existing=self._retiring.get(key)
            self._retiring[key]=(existing[0] if existing else sandbox,
                user_slot or bool(existing and existing[1]))
            if key not in self._deleting:
                self._deleting.add(key);delete_owner=True
        if delete_owner:
            await self._perform_tracked_delete(sandbox)

    async def _perform_tracked_delete(self,sandbox:Sandbox,*,
                                      turn_lease: tuple[str,str,int] | None = None)->None:
        key=self.sandbox_key(sandbox)
        try:
            if self.ownership:
                await self.ownership.mark_delete_pending(sandbox.handle,turn_lease=turn_lease)
            try:
                await self.backend.delete(sandbox)
            except SandboxNotFound:
                pass
            if self.ownership:
                await self.ownership.confirm_direct_release(sandbox.handle)
            async with self._lock:
                retired = self._retiring.pop(key, None)
                allocation_key=(sandbox.handle.provider,sandbox.handle.allocation_id)
                pending=self._pending_allocations.pop(allocation_key,None)
                retained=self._retained_allocations.pop(allocation_key,None)
                if pending is not None or retained is not None:
                    retired=(sandbox,True)
            if retired and retired[1]:
                self._release_user_slot()
                self._capacity_changed.set()
        finally:
            async with self._lock:
                self._deleting.discard(key)

    async def retry_deletions(self) -> None:
        async with self._lock:
            pending = list(self._retiring.values())
        for sandbox, user_slot in pending:
            try:
                await self._delete_tracked(sandbox, user_slot=user_slot)
            except Exception:
                event("sandbox.deletion.pending",level=logging.ERROR,sandbox_id=sandbox.id)

    async def _fill_harness(self, harness: Harness) -> None:
        while True:
            async with self._lock:
                if self._closed or len(self._warm[harness]) + self._creating[harness] >= self.targets[harness]:
                    return
                self._creating[harness] += 1
            sandbox = None
            try:
                identity="warm-"+identifier();profile=self.profile_resolver.resolve(
                    harness,self.images[harness])
                sandbox=await self.backend.create(SandboxCreateRequest(harness=harness,profile=profile,
                    environment={},allocation_id=identity,ttl_seconds=self.ttl_seconds))
                sandbox.warm = True
                async with self._lock:
                    if not self._closed:
                        self._warm[harness].append(sandbox)
                        sandbox = None
                if sandbox:
                    await self._delete_tracked(sandbox, user_slot=False)
                    return
            finally:
                async with self._lock:
                    self._creating[harness] -= 1

    def _schedule_refill(self, harness: Harness) -> None:
        if self._closed or self.targets[harness]<=len(self._warm[harness])+self._creating[harness]:
            return
        task = asyncio.create_task(self._fill_harness(harness), name="sandbox-refill-" + harness.value)
        self._refill.add(task)
        task.add_done_callback(self._refill.discard)
        task.add_done_callback(lambda value: logger.exception("Warm sandbox refill failed", exc_info=value.exception())
            if not value.cancelled() and value.exception() else None)

    async def _read_retained(self,handle:SandboxHandle)->Sandbox:
        # Only retry a read on the identical handle, never create, bind or execute.
        for delay, timeout in ((0,5), (.25,10), (2,15)):
            if delay:
                await asyncio.sleep(delay)
            try:
                async with asyncio.timeout(timeout):
                    return await self.backend.get(handle)
            except (TimeoutError, SandboxProviderUnavailable) as exc:
                failure=exc
        if isinstance(failure, SandboxProviderUnavailable):
            raise failure
        raise SandboxProviderUnavailable("sandbox_lookup_timeout",provider=handle.provider) from failure

    async def _verify_existing(self,sandbox:Sandbox,*,retained=False)->None:
        current=(await self._read_retained(sandbox.handle) if retained
                 else await self.backend.get(sandbox.handle))
        for name in ("expires_at","expires_at_monotonic","health_state","health_error",
                     "state","runtime_url","runtime_headers","runtime_endpoint_refresh_at_monotonic"):
            setattr(sandbox,name,getattr(current,name))

    async def ensure_remaining(self,sandbox:Sandbox,minimum_seconds:float,*,force=False)->Sandbox:
        remaining=SandboxRenewal.remaining(sandbox)
        if not force and remaining is not None and remaining>max(0,float(minimum_seconds)):
            return sandbox
        previous=sandbox;renewed=await self.backend.renew(sandbox,force=True)
        if renewed.id!=previous.id or renewed.handle!=previous.handle:
            raise RuntimeError("sandbox_renew_identity_mismatch")
        refreshed=SandboxRenewal.remaining(renewed)
        if refreshed is None or refreshed<max(0,float(minimum_seconds)):
            raise RuntimeError("sandbox_renewal_insufficient")
        if renewed is not previous:
            renewed.thread_id=previous.thread_id;renewed.turn_id=previous.turn_id
            renewed.reused=previous.reused;renewed.warm=previous.warm
            async with self._lock:
                if self._attached.get(previous.thread_id) is previous:
                    self._attached[previous.thread_id]=renewed
        return renewed

    async def _bind(self,sandbox:Sandbox,*,thread_id:str,turn_id:str,
                    minimum_remaining_seconds:float=0)->Sandbox:
        sandbox=await self.ensure_remaining(sandbox,max(
            self.renew_before_expiry_seconds,minimum_remaining_seconds))
        sandbox.warm=False;sandbox.thread_id=thread_id;sandbox.turn_id=turn_id
        return sandbox

    async def _reserve_user_slot(self,*,wait_for_capacity:bool=True) -> None:
        while True:
            evict=None;evict_thread=None;evict_expiry=None;waiter=None
            async with self._lock:
                if self._closed:
                    raise RuntimeError("sandbox_pool_closed")
                cleanup_pending=any(user_slot for _,user_slot in self._retiring.values())
                if self._user_slots.locked() and self._idle_since and not cleanup_pending:
                    evict_thread=min(self._idle_since,key=self._idle_since.get)
                    evict=(self._attached.get(evict_thread) if self.ownership
                        else self._attached.pop(evict_thread,None))
                    if not self.ownership:
                        self._idle_since.pop(evict_thread,None)
                        evict_expiry=self._expiry.pop(evict_thread,None)
                elif not self._user_slots.locked():
                    await self._user_slots.acquire()
                    return
                else:
                    if not wait_for_capacity:
                        raise SandboxCapacityUnavailable('No local sandbox capacity',provider=self.backend.provider)
                    self._capacity_changed.clear()
                    waiter=self._capacity_changed.wait()
            if evict_expiry:
                evict_expiry.cancel()
                await asyncio.gather(evict_expiry,return_exceptions=True)
            if evict:
                if self.ownership:
                    if not await self.ownership.mark_retained_delete_pending(evict.handle):
                        async with self._lock:
                            if self._attached.get(evict_thread) is evict:
                                self._idle_since.pop(evict_thread,None)
                        await asyncio.sleep(0)
                        continue
                    async with self._lock:
                        if self._attached.get(evict_thread) is evict:
                            self._attached.pop(evict_thread,None)
                            self._idle_since.pop(evict_thread,None)
                            evict_expiry=self._expiry.pop(evict_thread,None)
                    if evict_expiry:
                        evict_expiry.cancel()
                        await asyncio.gather(evict_expiry,return_exceptions=True)
                try:
                    await self._delete_tracked(evict)
                except Exception as exc:
                    if isinstance(exc,RuntimeError) and str(exc)=="sandbox_retained_cleanup_claimed":
                        continue
                    event("sandbox.eviction.cleanup_wait",level=logging.WARNING,
                        sandbox_id=evict.id,error_code=getattr(exc,"error_code",type(exc).__name__))
                    try:await asyncio.wait_for(self._capacity_changed.wait(),
                        timeout=self.cleanup_retry_seconds)
                    except asyncio.TimeoutError:pass
                    await self.retry_deletions()
            elif waiter:
                try:
                    await asyncio.wait_for(waiter,timeout=self.cleanup_retry_seconds)
                except asyncio.TimeoutError:
                    pass
                await self.retry_deletions()
                if self.ownership:
                    await self._reconcile_released_local()

    @observed("sandbox.acquire")
    async def acquire(self, *, thread_id: str, turn_id: str, harness: Harness,
                      environment: dict[str, str], image: str | None = None,
                      profile_id: str | None = None, revision: str | None = None,
                      retain_unresolved_allocation:bool=False,
                      before_create:Callable[[SandboxCreateRequest],Awaitable[None]]|None=None,
                      create:Callable[[SandboxCreateRequest],Awaitable[Sandbox]]|None=None,
                      allocation_id:str|None=None,wait_for_capacity:bool=True,
                      ownership_owner_id:str="",
                      workspace:PersistentWorkspaceMount|None=None,
                      minimum_remaining_seconds:float=0) -> Sandbox:
        started=time.monotonic()
        def acquired(source):
            event("sandbox.acquisition.completed",turn_id=turn_id,harness=harness.value,
                  operation=source,reused=source!="cold",duration_ms=round((time.monotonic()-started)*1000,3))
        async with self._thread_lock(thread_id):
            desired_image = image or self.images[harness]
            desired_profile=self.profile_resolver.resolve(harness,desired_image,
                profile_id=profile_id,revision=revision)
            explicit_allocation=bool(allocation_id)
            allocation_id=allocation_id or turn_id
            requested_allocation_id=allocation_id
            pending_key=(desired_profile.provider,allocation_id)
            slot_reserved = False
            async with self._lock:
                if self._closed:
                    raise RuntimeError("sandbox_pool_closed")
                attached = self._attached.get(thread_id)
                expiry = None
                incompatible=bool(attached and (attached.harness!=harness
                    or attached.compatibility_key!=desired_profile.compatibility_key
                    or (explicit_allocation and attached.handle.allocation_id!=allocation_id)))
                if incompatible:
                    self._attached.pop(thread_id, None)
                    self._idle_since.pop(thread_id, None)
                    expiry = self._expiry.pop(thread_id, None)
            if incompatible:
                if expiry:
                    expiry.cancel()
                await self._delete_tracked(attached)
                attached = None
            if attached:
                try:
                    identity=""
                    authorization=None
                    await self._verify_existing(attached,retained=True)
                    if self.ownership:
                        identity=self.ownership.identity(attached.handle.provider,attached.handle.allocation_id)
                        authorization=await self.ownership.authorization(identity,ownership_owner_id,thread_id)
                    if authorization:
                        await self.ownership.bind(identity,ownership_owner_id,thread_id,
                            owner_generation=authorization.owner_generation,
                            thread_generation=authorization.thread_generation)
                    attached=await self._bind(attached,thread_id=thread_id,turn_id=turn_id,
                        minimum_remaining_seconds=minimum_remaining_seconds)
                    async with self._lock:
                        expiry = self._expiry.pop(thread_id, None)
                        self._idle_since.pop(thread_id, None)
                    if expiry:
                        expiry.cancel()
                    attached.turn_id = turn_id
                    attached.reused = True
                    attached.health_state = "ready"
                    attached.state=SandboxState.READY
                    attached.health_error = ""
                    acquired("attached")
                    return attached
                except SandboxNotFound:
                    async with self._lock:
                        if self._attached.get(thread_id) is attached:
                            self._attached.pop(thread_id, None)
                        self._idle_since.pop(thread_id, None)
                        expiry = self._expiry.pop(thread_id, None)
                    if expiry:
                        expiry.cancel()
                    self._release_user_slot()
                    self._capacity_changed.set()
                    attached = None
                except BaseException as exc:
                    attached.health_state="unhealthy"
                    attached.health_error=type(exc).__name__
                    raise

            if self.ownership:
                request=SandboxCreateRequest(harness=harness,profile=desired_profile,
                    environment=environment,ttl_seconds=self.provision_ttl_seconds,
                    allocation_id=allocation_id,workspace=workspace)
                existing=await self.ownership.resume_create(
                    ownership_owner_id,thread_id,request)
                if existing is None:
                    existing=await self.ownership.resume_thread(
                        ownership_owner_id,thread_id,desired_profile.compatibility_key)
                    if existing:
                        allocation_id=existing["allocation_id"]
                        if not existing.get("profile_compatible",True):
                            handle=(SandboxHandle.from_mapping(existing["handle"])
                                if existing.get("handle") else None)
                            sandbox=(await self.backend.get(handle) if handle else
                                await self.backend.reconcile_create(
                                    SandboxScope(self.backend.namespace),allocation_id))
                            if sandbox is not None:
                                while True:
                                    try:
                                        await self._delete_tracked(sandbox,user_slot=False)
                                        break
                                    except Exception as exc:
                                        event("sandbox.profile_replacement.cleanup_wait",
                                            level=logging.WARNING,sandbox_id=sandbox.id,
                                            error_code=getattr(exc,"error_code",type(exc).__name__))
                                        await asyncio.sleep(self.cleanup_retry_seconds)
                            elif handle is not None:
                                await self.ownership.confirm_direct_release(handle)
                            else:
                                raise SandboxCreateOutcomeUnknown(
                                    "Incompatible sandbox requires reconciliation",
                                    provider=desired_profile.provider)
                            existing=None;allocation_id=requested_allocation_id
                if existing and existing["state"] != "RELEASED":
                    # An unanswered create still holds its original local slot.
                    # A peer recovering the same intent has no such reservation.
                    existing_key=(existing["provider"],existing["allocation_id"])
                    async with self._lock:
                        pending=self._pending_allocations.get(existing_key)
                    if pending and (pending[0]!=thread_id or
                            pending[1].compatibility_key!=desired_profile.compatibility_key):
                        raise SandboxProfileUnavailable("Pending allocation owner/profile mismatch",
                                                        provider=existing["provider"])
                    if not pending:
                        await self._reserve_user_slot(wait_for_capacity=wait_for_capacity)
                    try:
                        sandbox=None
                        if existing["handle"]:
                            handle=SandboxHandle.from_mapping(existing["handle"])
                            sandbox=(await self._read_retained(handle) if existing["state"]=="RETAINED"
                                     else await self.backend.get(handle))
                        else:
                            sandbox=await self.backend.reconcile_create(
                                SandboxScope(self.backend.namespace),allocation_id)
                            if sandbox is not None:
                                sandbox=self._restore_reconciled_identity(sandbox,
                                    decode_request(existing['request_json']))
                        if sandbox is None:
                            raise SandboxCreateOutcomeUnknown(
                                "Sandbox creation requires reconciliation",provider=desired_profile.provider)
                        # A retained handle was just verified by the read above.
                        if not existing["handle"] or existing["state"]!="RETAINED":
                            await self._verify_existing(sandbox)
                        await self.ownership.record_handle(existing["id"],sandbox.handle)
                        if (existing["state"] in {"CREATING","ALLOCATED"}
                                and decode_request(existing["request_json"]).ttl_seconds<self.ttl_seconds):
                            sandbox=await self.ensure_remaining(sandbox,max(
                                self.renew_before_expiry_seconds,minimum_remaining_seconds),force=True)
                        authorization=await self.ownership.authorization(
                            existing["id"],ownership_owner_id,thread_id)
                        await self.ownership.bind(existing["id"],ownership_owner_id,thread_id,
                            owner_generation=authorization.owner_generation,
                            thread_generation=authorization.thread_generation)
                        sandbox=await self._bind(sandbox,thread_id=thread_id,turn_id=turn_id,
                            minimum_remaining_seconds=minimum_remaining_seconds)
                        sandbox.thread_id=thread_id;sandbox.turn_id=turn_id;sandbox.reused=False
                        async with self._lock:
                            if self._closed:raise RuntimeError("sandbox_pool_closed")
                            self._attached[thread_id]=sandbox
                            self._pending_allocations.pop(existing_key,None)
                            self._retained_allocations.pop(existing_key,None)
                        acquired("retained")
                        return sandbox
                    except SandboxNotFound:
                        if not pending:
                            self._release_user_slot()
                        if not existing.get("handle"):
                            raise SandboxCreateOutcomeUnknown("Unconfirmed allocation requires reconciliation",
                                provider=existing["provider"])
                        handle=SandboxHandle.from_mapping(existing["handle"])
                        await self.ownership.confirm_direct_release(handle)
                        if pending:
                            await self.forget_absent_allocation(*existing_key)
                        if explicit_allocation:
                            raise
                        allocation_id=turn_id
                    except BaseException:
                        if not pending:
                            self._release_user_slot()
                        raise

            async with self._lock:
                if pending_key in self._pending_allocations or pending_key in self._retained_allocations:
                    raise SandboxCreateOutcomeUnknown('Allocation requires reconciliation',
                        provider=desired_profile.provider)
            await self._reserve_user_slot(wait_for_capacity=wait_for_capacity)
            slot_reserved=True

            try:
                async with self._lock:
                    if self._closed:
                        raise RuntimeError("sandbox_pool_closed")
                    incompatible_warm=[value for value in self._warm[harness]
                        if value.compatibility_key!=desired_profile.compatibility_key]
                    self._warm[harness]=[value for value in self._warm[harness]
                        if value.compatibility_key==desired_profile.compatibility_key]
                    # Prefer the compatible instance closest to expiry that still
                    # has enough local TTL. Provider verification remains mandatory.
                    warm=self._warm[harness]
                    if warm and not retain_unresolved_allocation and workspace is None:
                        def priority(item):
                            remaining=SandboxRenewal.remaining(item)
                            if remaining is None:return (1,0)
                            if remaining<=minimum_remaining_seconds:return (2,-remaining)
                            return (0,remaining)
                        sandbox=warm.pop(min(range(len(warm)),key=lambda i:priority(warm[i])))
                    else:
                        sandbox=None
                    used_warm=sandbox is not None
                for stale in incompatible_warm:
                    await self._delete_tracked(stale,user_slot=False)
                if sandbox:
                    # Pristine warm instances do not contain a user token. Runtime injection
                    # happens through its control endpoint after ownership is frozen.
                    try:
                        await self._verify_existing(sandbox)
                        identity=""
                        authorization=None
                        if self.ownership:
                            request=SandboxCreateRequest(harness=harness,profile=sandbox.profile,
                                environment={},ttl_seconds=self.ttl_seconds,
                                allocation_id=sandbox.handle.allocation_id,workspace=workspace)
                            identity=await self.ownership.record_existing(
                                ownership_owner_id,thread_id,request,sandbox.handle)
                            authorization=await self.ownership.authorization(
                                identity,ownership_owner_id,thread_id)
                            async with self._lock:
                                self._pending_allocations[pending_key]=(thread_id,sandbox.profile)
                        if authorization:
                            await self.ownership.bind(identity,ownership_owner_id,thread_id,
                                owner_generation=authorization.owner_generation,
                                thread_generation=authorization.thread_generation)
                        sandbox=await self._bind(sandbox,thread_id=thread_id,turn_id=turn_id,
                            minimum_remaining_seconds=minimum_remaining_seconds)
                        sandbox.warm = False
                    except SandboxNotFound:
                        used_warm=False
                        sandbox=await self._create_for_owner(SandboxCreateRequest(harness=harness,
                            profile=desired_profile,environment=environment,
                            ttl_seconds=self.provision_ttl_seconds,allocation_id=allocation_id,
                            workspace=workspace),
                            thread_id,retain_unresolved_allocation,before_create,create,
                            ownership_owner_id,wait_for_capacity)
                    except asyncio.CancelledError:
                        cleanup=asyncio.create_task(self._delete_tracked(sandbox,user_slot=False))
                        try:await asyncio.shield(cleanup)
                        except asyncio.CancelledError:await cleanup
                        raise
                    except Exception:
                        await self._delete_tracked(sandbox,user_slot=False)
                        raise
                else:
                    sandbox=await self._create_for_owner(SandboxCreateRequest(harness=harness,
                        profile=desired_profile,environment=environment,
                        ttl_seconds=self.provision_ttl_seconds,allocation_id=allocation_id,
                        workspace=workspace),
                        thread_id,retain_unresolved_allocation,before_create,create,
                        ownership_owner_id,wait_for_capacity)
                if self.ownership:
                    if not used_warm and self.provision_ttl_seconds<self.ttl_seconds:
                        sandbox=await self.ensure_remaining(sandbox,max(
                            self.renew_before_expiry_seconds,minimum_remaining_seconds),force=True)
                    identity=self.ownership.identity(sandbox.handle.provider,sandbox.handle.allocation_id)
                    authorization=await self.ownership.authorization(identity,ownership_owner_id,thread_id)
                    await self.ownership.bind(identity,ownership_owner_id,thread_id,
                        owner_generation=authorization.owner_generation,
                        thread_generation=authorization.thread_generation)
                sandbox.thread_id = thread_id
                sandbox.turn_id = turn_id
                sandbox.reused = False
                async with self._lock:
                    closed = self._closed
                    if not closed:
                        self._attached[thread_id] = sandbox
                        self._pending_allocations.pop(pending_key,None)
                if closed:
                    # The local exception path releases this reservation.
                    await self._delete_tracked(sandbox, user_slot=False)
                    async with self._lock:self._pending_allocations.pop(pending_key,None)
                    raise RuntimeError("sandbox_pool_closed")
            except BaseException:
                if self.ownership and 'sandbox' in locals() and sandbox and sandbox.handle:
                    await self.ownership.mark_delete_pending(sandbox.handle)
                async with self._lock:pending=pending_key in self._pending_allocations
                if not pending:
                    self._release_user_slot()
                    self._capacity_changed.set()
                raise
            self._schedule_refill(harness)
            acquired("warm" if used_warm else "cold")
            return sandbox

    @observed("sandbox.adopt")
    async def adopt(self, sandbox: Sandbox, *, thread_id: str, turn_id: str,
                    expected_profile:SandboxProfile|None=None, ownership_owner_id:str="",
                    workspace:PersistentWorkspaceMount|None=None) -> Sandbox:
        async with self._thread_lock(thread_id):
            expected_profile=expected_profile or self.profile_resolver.resolve(
                sandbox.harness,self.images[sandbox.harness])
            if sandbox.compatibility_key!=expected_profile.compatibility_key:
                raise SandboxProfileUnavailable("Sandbox profile is incompatible with this release",
                    provider=self.backend.provider)
            if self.ownership:
                request=SandboxCreateRequest(harness=sandbox.harness,profile=expected_profile,
                    environment={},ttl_seconds=self.ttl_seconds,
                    allocation_id=sandbox.handle.allocation_id,workspace=workspace)
                identity=await self.ownership.record_existing(
                    ownership_owner_id,thread_id,request,sandbox.handle)
                authorization=await self.ownership.authorization(identity,ownership_owner_id,thread_id)
            async with self._lock:
                if self._closed:
                    raise RuntimeError("sandbox_pool_closed")
                existing = self._attached.get(thread_id)
                if existing:
                    if self.sandbox_key(existing)!=self.sandbox_key(sandbox):
                        raise RuntimeError("Thread already owns another sandbox")
                    if self.ownership:
                        await self.ownership.bind(identity,ownership_owner_id,thread_id,
                            owner_generation=authorization.owner_generation,
                            thread_generation=authorization.thread_generation)
                    return existing
                pending_key=(sandbox.handle.provider,sandbox.handle.allocation_id)
                pending=self._pending_allocations.get(pending_key)
                retained=self._retained_allocations.get(pending_key)
                if retained and retained!=expected_profile.compatibility_key:
                    raise SandboxProfileUnavailable('Retained allocation profile mismatch',provider=sandbox.handle.provider)
                if pending and (pending[0]!=thread_id or
                        pending[1].compatibility_key!=expected_profile.compatibility_key):
                    raise SandboxProfileUnavailable('Pending allocation owner/profile mismatch',
                        provider=sandbox.handle.provider)
            if not pending and not retained:await self._reserve_user_slot()
            try:
                await self._verify_existing(sandbox)
                if self.ownership:
                    await self.ownership.bind(identity,ownership_owner_id,thread_id,
                        owner_generation=authorization.owner_generation,
                        thread_generation=authorization.thread_generation)
                sandbox=await self._bind(sandbox,thread_id=thread_id,turn_id=turn_id)
                sandbox.thread_id = thread_id
                sandbox.turn_id = turn_id
                sandbox.warm = False
                async with self._lock:
                    if self._closed:
                        raise RuntimeError("sandbox_pool_closed")
                    self._attached[thread_id] = sandbox
                    self._pending_allocations.pop(pending_key,None)
                    self._retained_allocations.pop(pending_key,None)
                return sandbox
            except BaseException:
                if not pending and not retained:
                    self._release_user_slot()
                    self._capacity_changed.set()
                raise

    @observed("sandbox.release")
    async def release(self, sandbox: Sandbox, *, keep_attached: bool, keepalive_seconds: int = 0) -> None:
        async with self._thread_lock(sandbox.thread_id):
            async with self._lock:
                if self._attached.get(sandbox.thread_id) is not sandbox:
                    return
                if keep_attached:
                    if self.ownership:
                        remaining=SandboxRenewal.remaining(sandbox)
                        margin=max(1,min(60,self.ttl_seconds//10))
                        effective=(min(keepalive_seconds,max(0,int(remaining-margin)))
                            if remaining is not None else 0)
                        await self.ownership.mark_retained(sandbox.handle, effective)
                    self._attached[sandbox.thread_id] = sandbox
                    previous = self._expiry.pop(sandbox.thread_id, None)
                    if previous:
                        previous.cancel()
                    if not self.ownership:
                        self._expiry[sandbox.thread_id] = asyncio.create_task(
                            self._expire(sandbox.thread_id, sandbox, keepalive_seconds),
                            name="sandbox-expire-" + sandbox.thread_id,
                        )
                    self._idle_since[sandbox.thread_id] = time.monotonic()
                    self._capacity_changed.set()
                    return
                self._attached.pop(sandbox.thread_id, None)
                self._idle_since.pop(sandbox.thread_id, None)
            await self._delete_tracked(sandbox)

    async def detach(self, sandbox: Sandbox) -> None:
        """Forget a sandbox after this process loses ownership without deleting it."""
        async with self._thread_lock(sandbox.thread_id):
            async with self._lock:
                if self._attached.get(sandbox.thread_id) is not sandbox:
                    return
                self._attached.pop(sandbox.thread_id, None)
                self._idle_since.pop(sandbox.thread_id, None)
                expiry = self._expiry.pop(sandbox.thread_id, None)
            if expiry:
                expiry.cancel()
            self._release_user_slot()
            self._capacity_changed.set()

    async def discard_thread(self, thread_id: str) -> None:
        async with self._thread_lock(thread_id):
            async with self._lock:
                expiry = self._expiry.pop(thread_id, None)
                sandbox = self._attached.pop(thread_id, None)
                self._idle_since.pop(thread_id, None)
                retiring = {self.sandbox_key(value): (value, user_slot)
                    for value, user_slot in self._retiring.values() if value.thread_id == thread_id}
                if sandbox:
                    retiring[self.sandbox_key(sandbox)] = (sandbox, True)
            if expiry:
                expiry.cancel()
            for value, user_slot in retiring.values():
                await self._delete_tracked(value, user_slot=user_slot)
            async with self._lock:
                if (any(value.thread_id == thread_id for value, _ in self._retiring.values())
                        or any(owner == thread_id for owner, _ in self._pending_allocations.values())):
                    raise RuntimeError("sandbox_cleanup_pending")

    async def _expire(self, thread_id: str, sandbox: Sandbox, seconds: int) -> None:
        try:
            await asyncio.sleep(max(0, seconds))
            async with self._thread_lock(thread_id):
                async with self._lock:
                    if self._attached.get(thread_id) is not sandbox:
                        return
                    self._attached.pop(thread_id, None)
                    self._idle_since.pop(thread_id, None)
                    self._expiry.pop(thread_id, None)
                await self._delete_tracked(sandbox)
        except asyncio.CancelledError:
            raise
        except Exception:
            event("sandbox.expiry.delete_failed",level=logging.ERROR,sandbox_id=sandbox.id)

    async def close(self, *, preserve_sandbox_ids: set[str] | None = None,
                    preserve_sandbox_keys:set[tuple[str,str]]|None=None) -> None:
        preserve_sandbox_ids = preserve_sandbox_ids or set()
        preserve_sandbox_keys=preserve_sandbox_keys or set()
        async with self._lock:
            self._closed = True
            self._capacity_changed.set()
            values = [*self._attached.values(), *(item for rows in self._warm.values() for item in rows)]
            expiry = list(self._expiry.values())
            refill = list(self._refill)
            self._refill.clear()
            self._expiry.clear()
            self._attached.clear()
            self._idle_since.clear()
            self._warm.clear()
        for task in expiry:
            task.cancel()
        for task in refill:
            task.cancel()
        if expiry:
            await asyncio.gather(*expiry, return_exceptions=True)
        if refill:
            await asyncio.gather(*refill, return_exceptions=True)
        for sandbox in values:
            if (sandbox.id not in preserve_sandbox_ids
                    and self.sandbox_key(sandbox) not in preserve_sandbox_keys):
                try:
                    await self._delete_tracked(sandbox, user_slot=not sandbox.warm)
                except Exception:
                    event("sandbox.shutdown.delete_pending",level=logging.WARNING,sandbox_id=sandbox.id)
        await self.retry_deletions()
