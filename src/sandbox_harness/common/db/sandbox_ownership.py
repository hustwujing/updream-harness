"""Durable Thread sandbox intent, binding and fenced cleanup accounting.

This repository does no provider I/O. Cleanup requires confirmed deletion or
absence. For a finished primary Turn with an unknown create outcome, a scoped
empty observation may prove absence once the frozen sandbox lifetime has elapsed.
"""
from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import func, or_, select

from sandbox_harness.common.contracts.domain import identifier, TERMINAL, TurnState, now
from sandbox_harness.common.contracts.sandbox_contracts import SandboxHandle
from sandbox_harness.common.sandbox.allocation_identity import encode_request, create_failure_kind
from .domain_database import DomainLifecycle, DomainScope
from .models import SandboxAuditRow, ThreadRow, TurnRow, canonical_digest, canonical_json, utc_datetime
from .ownership_models import SandboxOwnershipRow


class SandboxOwnership:
    def __init__(self, core, namespace):
        if core.domain != "core":
            raise ValueError("sandbox_ownership_authority_invalid")
        self.core, self.namespace = core, namespace

    def identity(self, provider, allocation_id):
        return canonical_digest([self.namespace, provider, allocation_id])

    async def lock_capacity(self, db):
        await self.core.handoff._identity_lock(db, "sandbox-ownership-capacity", self.namespace)

    def live_allocations(self):
        return select(SandboxOwnershipRow.id).where(
            SandboxOwnershipRow.namespace == self.namespace, SandboxOwnershipRow.state != "RELEASED")

    async def occupied_capacity(self, db, *, exclude_reservation_for: str | None = None) -> int:
        allocations = self.live_allocations()
        reservations = select(TurnRow.id).where(
            TurnRow.admitted_at.is_not(None),
            TurnRow.state.not_in([state.value for state in TERMINAL]),
            ~allocations.where(SandboxOwnershipRow.thread_id == TurnRow.thread_id).exists())
        if exclude_reservation_for is not None:
            reservations = reservations.where(TurnRow.id != exclude_reservation_for)
        occupied = select(func.count()).select_from(allocations.subquery()).scalar_subquery()
        reserved = select(func.count()).select_from(reservations.subquery()).scalar_subquery()
        return await db.scalar(select(occupied + reserved))

    @staticmethod
    def _usage_identity(row):
        handle=json.loads(row.handle_json or '{}')
        sandbox_id=str(handle.get('sandbox_id') or '')
        if not sandbox_id:raise RuntimeError('sandbox_usage_identity_missing')
        return 'sandbox:'+canonical_digest(['sandbox-usage',row.id,row.provider,sandbox_id])

    @staticmethod
    def _view(row):
        if row is None:
            return None
        result = {name: getattr(row, name) for name in ("id", "namespace", "provider", "allocation_id",
            "owner_id", "thread_id", "profile_key", "state", "operation_id", "claim_owner", "claim_generation",
            "claim_expires_at", "retained_until", "error_code", "request_json")}
        if row.state=="RELEASED":
            result["error_code"]=""
        result["handle"] = json.loads(row.handle_json) if row.handle_json else None
        return result

    async def get(self, identity):
        async with self.core.connections() as db:
            row = await db.get(SandboxOwnershipRow, identity)
            return self._view(row) if row and row.namespace == self.namespace else None

    @staticmethod
    def _same_intent(row, request):
        # A rollout may change provisioning duration. Never mutate the lifetime
        # of a previously issued intent or relax any other identity field.
        candidate=json.loads(encode_request(request))
        candidate["ttl_seconds"]=json.loads(row.request_json)["ttl_seconds"]
        return canonical_digest(candidate)==row.request_digest

    async def note_create_uncertain(self, identity, error):
        async with self.core.transaction() as db:
            row=await db.get(SandboxOwnershipRow,identity,with_for_update=True)
            if not row or row.namespace!=self.namespace or row.state!="CREATING":
                return
            row.error_code="primary_create_"+create_failure_kind(error)
            db.add(SandboxAuditRow(id=identifier(),thread_id=row.thread_id,owner_id=row.owner_id,
                action="primary.create.unknown",created_at=now(),
                detail_json=canonical_json({"reason":row.error_code,"allocation_key":row.id})))

    async def resume_create(self, owner_id, thread_id, request):
        """Return the immutable existing intent; never authorizes a second create."""
        identity = self.identity(request.profile.provider, request.allocation_id)
        async with self.core.connections() as db:
            row = await db.get(SandboxOwnershipRow, identity)
            if row is None:
                return None
            if (row.namespace != self.namespace or row.owner_id != owner_id
                    or row.thread_id != thread_id or not self._same_intent(row,request)):
                raise ValueError("sandbox_ownership_identity_conflict")
            return self._view(row)

    async def resume_thread(self, owner_id, thread_id, profile_key):
        """Resolve the one durable allocation retained for a Thread after process loss."""
        async with self.core.connections() as db:
            rows = (await db.scalars(select(SandboxOwnershipRow).where(
                SandboxOwnershipRow.namespace == self.namespace,
                SandboxOwnershipRow.owner_id == owner_id,
                SandboxOwnershipRow.thread_id == thread_id,
                SandboxOwnershipRow.state.in_(["CREATING", "ALLOCATED", "LIVE", "RETAINED"])))).all()
            if len(rows) > 1:
                raise RuntimeError("sandbox_thread_ownership_conflict")
            if not rows:
                return None
            row=rows[0]
            return {**self._view(row),"profile_compatible":row.profile_key==profile_key}

    async def thread_cleanup_pending(self, owner_id: str, thread_id: str) -> bool:
        async with self.core.connections() as db:
            return await db.scalar(select(SandboxOwnershipRow.id).where(
                SandboxOwnershipRow.namespace == self.namespace,
                SandboxOwnershipRow.owner_id == owner_id,
                SandboxOwnershipRow.thread_id == thread_id,
                SandboxOwnershipRow.operation_id == "",
                SandboxOwnershipRow.state.in_(["DELETE_PENDING", "ABSENT"])).limit(1)) is not None

    async def abandon_unstarted_binding(self, owner_id: str, thread_id: str, turn_id: str,
                                        lease_owner: str, generation: int) -> None:
        """Hand off pre-Runtime ownership to cleanup under the ending Turn's lease."""
        async with self.core.transaction() as db:
            row=await db.scalar(select(SandboxOwnershipRow).where(
                SandboxOwnershipRow.namespace==self.namespace,
                SandboxOwnershipRow.owner_id==owner_id,
                SandboxOwnershipRow.thread_id==thread_id,
                or_(SandboxOwnershipRow.state=="LIVE",
                    (SandboxOwnershipRow.allocation_id==turn_id)
                    & SandboxOwnershipRow.state.in_(["CREATING", "ALLOCATED"])),
                SandboxOwnershipRow.operation_id=="").with_for_update())
            turn=await db.get(TurnRow,turn_id,with_for_update=True)
            if (turn is None or turn.thread_id!=thread_id or turn.lease_owner!=lease_owner
                    or turn.recovery_generation!=generation or turn.lease_expires_at is None
                    or utc_datetime(turn.lease_expires_at)<=now()
                    or turn.runtime_execution_id):
                raise RuntimeError("stale_turn_lease")
            if row:
                row.state="DELETE_PENDING"
                row.retained_until=None
                row.next_attempt_at=None
                row.updated_at=now()

    async def begin_create(self, owner_id, thread_id, request, *, capacity_limit: int = 0):
        if capacity_limit < 0:
            raise ValueError("sandbox_ownership_capacity_invalid")
        identity = self.identity(request.profile.provider, request.allocation_id)
        encoded = encode_request(request)
        digest = canonical_digest(json.loads(encoded))
        async with self.core.transaction() as db:
            await self.core.handoff._identity_lock(db, "sandbox-ownership", identity)
            row = await db.get(SandboxOwnershipRow, identity)
            if row:
                if row.owner_id != owner_id or row.thread_id != thread_id or not self._same_intent(row,request):
                    raise ValueError("sandbox_ownership_identity_conflict")
                if (row.state == "RELEASED" and row.absent_confirmed_at is not None
                        and row.capacity_released_at is not None):
                    version = await self.core.lifecycle.admit(db, owner_id, thread_id)
                    timestamp=now()
                    if capacity_limit:
                        await self.lock_capacity(db)
                        if await self.occupied_capacity(db,exclude_reservation_for=request.allocation_id)>=capacity_limit:
                            raise RuntimeError("sandbox_ownership_capacity_wait")
                    row.request_json, row.request_digest = encoded, digest
                    row.state = "CREATING"
                    row.owner_generation = version.owner_generation
                    row.thread_generation = version.thread_generation
                    row.handle_json = ""
                    row.operation_id = ""
                    row.claim_owner = ""
                    row.claim_expires_at = None
                    row.retained_until = None
                    row.next_attempt_at = None
                    row.attempts = 0
                    row.error_code = ""
                    row.absent_confirmed_at = None
                    row.capacity_released_at = None
                    row.created_at = timestamp
                    row.updated_at = timestamp
                    return identity
                raise RuntimeError("sandbox_creation_requires_reconciliation")
            if capacity_limit:
                await self.lock_capacity(db)
                occupied = await self.occupied_capacity(db, exclude_reservation_for=request.allocation_id)
                if occupied >= capacity_limit:
                    raise RuntimeError("sandbox_ownership_capacity_wait")
            version = await self.core.lifecycle.admit(db, owner_id, thread_id)
            thread = await db.scalar(select(ThreadRow).where(ThreadRow.id == thread_id,
                ThreadRow.owner_id == owner_id).with_for_update())
            if thread is None:
                raise KeyError("thread_not_found")
            if await db.scalar(select(SandboxOwnershipRow.id).where(
                    SandboxOwnershipRow.namespace == self.namespace,
                    SandboxOwnershipRow.thread_id == thread_id,
                    SandboxOwnershipRow.state.in_(["CREATING", "ALLOCATED", "DELETE_PENDING", "ABSENT"])).limit(1)):
                raise RuntimeError("sandbox_creation_requires_reconciliation")
            db.add(SandboxOwnershipRow(id=identity, namespace=self.namespace, provider=request.profile.provider,
                allocation_id=request.allocation_id, owner_id=owner_id, thread_id=thread_id,
                profile_key=request.profile.compatibility_key, request_json=encoded, request_digest=digest,
                owner_generation=version.owner_generation, thread_generation=version.thread_generation,
                state="CREATING", created_at=now(), updated_at=now()))
        return identity

    async def record_handle(self, identity, handle: SandboxHandle):
        async with self.core.transaction() as db:
            row = await db.get(SandboxOwnershipRow, identity, with_for_update=True)
            if (row is None or row.namespace != self.namespace or row.provider != handle.provider
                    or row.allocation_id != handle.allocation_id or row.profile_key != handle.profile_key
                    or json.loads(row.request_json)["profile"]["revision"] != handle.revision):
                raise ValueError("sandbox_ownership_handle_conflict")
            encoded = canonical_json(handle.to_mapping())
            if row.handle_json and row.handle_json != encoded:
                raise ValueError("sandbox_ownership_handle_conflict")
            row.handle_json = encoded
            if row.state == "CREATING":
                row.state = "ALLOCATED"
            row.updated_at = now()

    async def record_existing(self, owner_id, thread_id, request, handle: SandboxHandle):
        """Take durable ownership of a provider object before binding it."""
        identity = self.identity(handle.provider, handle.allocation_id)
        encoded = encode_request(request)
        digest = canonical_digest(json.loads(encoded))
        async with self.core.transaction() as db:
            await self.core.handoff._identity_lock(db, "sandbox-ownership", identity)
            await self.lock_capacity(db)
            version = await self.core.lifecycle.admit(db, owner_id, thread_id)
            row = await db.get(SandboxOwnershipRow, identity)
            if row:
                if (row.owner_id != owner_id or row.thread_id != thread_id
                        or not self._same_intent(row,request) or row.handle_json != canonical_json(handle.to_mapping())):
                    raise ValueError("sandbox_ownership_identity_conflict")
                return identity
            thread = await db.scalar(select(ThreadRow).where(ThreadRow.id == thread_id,
                ThreadRow.owner_id == owner_id).with_for_update())
            if thread is None:
                raise KeyError("thread_not_found")
            db.add(SandboxOwnershipRow(id=identity, namespace=self.namespace, provider=handle.provider,
                allocation_id=handle.allocation_id, owner_id=owner_id, thread_id=thread_id,
                profile_key=handle.profile_key, request_json=encoded, request_digest=digest,
                handle_json=canonical_json(handle.to_mapping()), owner_generation=version.owner_generation,
                thread_generation=version.thread_generation, state="ALLOCATED",
                created_at=now(), updated_at=now()))
        return identity

    async def authorization(self, identity, owner_id, thread_id):
        async with self.core.transaction() as db:
            version = await self.core.lifecycle.admit(db, owner_id, thread_id)
            row = await db.get(SandboxOwnershipRow, identity, with_for_update=True)
            if (row is not None and row.claim_owner and row.claim_expires_at is not None
                    and utc_datetime(row.claim_expires_at) > now()):
                raise RuntimeError("sandbox_retained_cleanup_claimed")
            if (row is None or row.namespace != self.namespace or row.owner_id != owner_id
                    or row.thread_id != thread_id or not row.handle_json
                    or row.state not in {"ALLOCATED", "LIVE", "RETAINED"}):
                raise ValueError("sandbox_ownership_binding_conflict")
            if (row.owner_generation != version.owner_generation
                    or row.thread_generation != version.thread_generation):
                raise RuntimeError("sandbox_ownership_generation_stale")
            return version

    async def bind(self, identity, owner_id, thread_id, *, owner_generation, thread_generation):
        async with self.core.transaction() as db:
            version = await self.core.lifecycle.admit(db, owner_id, thread_id,
                owner_generation=owner_generation, generation=thread_generation)
            row = await db.get(SandboxOwnershipRow, identity, with_for_update=True)
            if (row is not None and row.claim_owner and row.claim_expires_at is not None
                    and utc_datetime(row.claim_expires_at) > now()):
                raise RuntimeError("sandbox_retained_cleanup_claimed")
            if (row is None or row.namespace != self.namespace or row.owner_id != owner_id
                    or row.thread_id != thread_id or not row.handle_json
                    or row.state not in {"ALLOCATED", "LIVE", "RETAINED"}):
                raise ValueError("sandbox_ownership_binding_conflict")
            if (row.owner_generation != version.owner_generation
                    or row.thread_generation != version.thread_generation):
                raise RuntimeError("sandbox_ownership_generation_stale")
            row.state = "LIVE"
            row.error_code = ""
            row.retained_until = None
            row.next_attempt_at = None
            row.claim_owner, row.claim_expires_at = "", None
            row.updated_at = now()
            return SandboxHandle.from_mapping(json.loads(row.handle_json))

    async def mark_retained(self, handle: SandboxHandle, keepalive_seconds: int):
        if not 0 <= keepalive_seconds <= 86400:
            raise ValueError("sandbox_retention_invalid")
        identity = self.identity(handle.provider, handle.allocation_id)
        async with self.core.transaction() as db:
            row = await db.get(SandboxOwnershipRow, identity, with_for_update=True)
            if (row is None or row.namespace != self.namespace
                    or row.handle_json != canonical_json(handle.to_mapping())):
                raise ValueError("sandbox_ownership_handle_conflict")
            if row.state not in {"LIVE", "RETAINED"}:
                raise RuntimeError("sandbox_retention_state_conflict")
            timestamp = now()
            row.state = "RETAINED"
            row.retained_until = timestamp + timedelta(seconds=keepalive_seconds)
            row.next_attempt_at = None
            row.error_code = ""
            row.updated_at = timestamp
            return row.retained_until

    async def mark_delete_pending(self, handle: SandboxHandle, *,
                                  turn_lease: tuple[str,str,int] | None = None):
        identity = self.identity(handle.provider, handle.allocation_id)
        async with self.core.transaction() as db:
            row = await db.get(SandboxOwnershipRow, identity, with_for_update=True)
            if row is None:
                return False
            if row.handle_json != canonical_json(handle.to_mapping()):
                raise ValueError("sandbox_ownership_handle_conflict")
            if (row.claim_owner and row.claim_expires_at is not None
                    and utc_datetime(row.claim_expires_at) > now()):
                raise RuntimeError("sandbox_retained_cleanup_claimed")
            if row.state == "LIVE":
                thread=await db.get(ThreadRow,row.thread_id)
                active=(await db.get(TurnRow,thread.active_turn_id,with_for_update=True)
                    if thread and thread.active_turn_id else None)
                if (active and active.state not in
                        {TurnState.CLEANING.value,*(state.value for state in TERMINAL)}):
                    if (turn_lease is None or turn_lease!=(active.id,active.lease_owner,
                            active.recovery_generation) or active.lease_expires_at is None
                            or utc_datetime(active.lease_expires_at)<=now()):
                        raise RuntimeError("sandbox_active_turn")
            if row.state != "RELEASED":
                row.state = "DELETE_PENDING"
                row.retained_until = None
                row.updated_at = now()
            return True

    async def mark_retained_delete_pending(self, handle: SandboxHandle) -> bool:
        """Claim an idle attachment for capacity eviction before provider I/O."""
        identity = self.identity(handle.provider, handle.allocation_id)
        async with self.core.transaction() as db:
            row = await db.get(SandboxOwnershipRow, identity, with_for_update=True)
            if (row is None or row.namespace != self.namespace
                    or row.handle_json != canonical_json(handle.to_mapping())
                    or row.state != "RETAINED"
                    or (row.claim_owner and row.claim_expires_at is not None
                        and utc_datetime(row.claim_expires_at) > now())):
                return False
            row.state = "DELETE_PENDING"
            row.retained_until = None
            row.updated_at = now()
            return True

    async def confirm_direct_release(self, handle: SandboxHandle):
        identity = self.identity(handle.provider, handle.allocation_id)
        async with self.core.transaction() as db:
            row = await db.get(SandboxOwnershipRow, identity, with_for_update=True)
            if row is None:
                return False
            if row.handle_json != canonical_json(handle.to_mapping()):
                raise ValueError("sandbox_ownership_handle_conflict")
            if row.state != "RELEASED":
                timestamp = now()
                row.state = "RELEASED"
                row.error_code = ""
                row.absent_confirmed_at = row.absent_confirmed_at or timestamp
                row.capacity_released_at = timestamp
                row.claim_owner, row.claim_expires_at = "", None
                row.retained_until, row.next_attempt_at = None, None
                row.updated_at = timestamp
                await self.core._record_usage_locked(db,idempotency_key=self._usage_identity(row),
                    owner_id=row.owner_id,thread_id=row.thread_id,turn_id="",job_id="",
                    kind="sandbox_seconds",amount=max(0,int((timestamp-
                        utc_datetime(row.created_at)).total_seconds())),unit="second",
                    source="sandbox")
            return True

    async def reject_unstarted_create(self, identity):
        """Release only a provider request proven rejected before acceptance."""
        async with self.core.transaction() as db:
            row = await db.get(SandboxOwnershipRow, identity, with_for_update=True)
            if row is None:
                raise ValueError("sandbox_ownership_missing")
            if row.state == "RELEASED":
                return
            if row.state != "CREATING" or row.handle_json:
                raise RuntimeError("sandbox_create_rejection_not_safe")
            timestamp = now()
            row.state = "RELEASED"
            row.error_code = "sandbox_create_rejected"
            row.absent_confirmed_at = timestamp
            row.capacity_released_at = timestamp
            row.updated_at = timestamp

    async def request_cleanup(self, db, proposal):
        if proposal.action not in {"archive", "delete"}:
            return
        scope = await db.get(DomainScope, proposal.scope_id)
        if scope is None or scope.frozen_by != proposal.operation_id or scope.generation != proposal.generation:
            raise RuntimeError("stale_sandbox_cleanup_operation")
        rows = (await db.scalars(select(SandboxOwnershipRow).where(
            SandboxOwnershipRow.namespace == self.namespace, SandboxOwnershipRow.owner_id == proposal.owner_id,
            SandboxOwnershipRow.thread_id == proposal.thread_id,
            SandboxOwnershipRow.state != "RELEASED").with_for_update())).all()
        for row in rows:
            if row.operation_id and row.operation_id != proposal.operation_id:
                raise RuntimeError("sandbox_cleanup_already_owned")
            row.operation_id = proposal.operation_id
            if row.state != "ABSENT":
                row.state = "DELETE_PENDING"
            row.updated_at = now()

    async def cleanup_ready(self, db, proposal):
        if proposal.action not in {"archive", "delete"}:
            return True
        return await db.scalar(select(SandboxOwnershipRow.id).where(
            SandboxOwnershipRow.namespace == self.namespace, SandboxOwnershipRow.thread_id == proposal.thread_id,
            SandboxOwnershipRow.state != "RELEASED").limit(1)) is None

    async def claim_cleanup(self, owner, *, limit=16, lease_seconds=30):
        if not owner or not 1 <= limit <= 100 or not 1 <= lease_seconds <= 300:
            raise ValueError("sandbox_cleanup_claim_invalid")
        async with self.core.transaction() as db:
            rows = (await db.scalars(select(SandboxOwnershipRow).join(DomainLifecycle,
                DomainLifecycle.id == SandboxOwnershipRow.operation_id).where(
                SandboxOwnershipRow.namespace == self.namespace,
                SandboxOwnershipRow.state.in_(["DELETE_PENDING", "ABSENT"]),
                DomainLifecycle.phase == "committing",
                or_(SandboxOwnershipRow.claim_expires_at.is_(None), SandboxOwnershipRow.claim_expires_at <= now()),
                or_(SandboxOwnershipRow.next_attempt_at.is_(None), SandboxOwnershipRow.next_attempt_at <= now()))
                .order_by(SandboxOwnershipRow.created_at).limit(limit).with_for_update(
                    of=SandboxOwnershipRow, skip_locked=True))).all()
            for row in rows:
                row.claim_owner, row.claim_generation = owner, row.claim_generation + 1
                row.claim_expires_at = now() + timedelta(seconds=lease_seconds)
                row.updated_at = now()
            return [self._view(row) for row in rows]

    async def claim_retained_cleanup(self, owner, *, limit=16, lease_seconds=30):
        if not owner or not 1 <= limit <= 100 or not 1 <= lease_seconds <= 300:
            raise ValueError("sandbox_cleanup_claim_invalid")
        timestamp = now()
        # A new head can arrive during the previous 60 s backoff. Only accelerate
        # inconclusive inventory reads, never provider failures or live claims.
        waiting = select(ThreadRow.id).join(TurnRow, TurnRow.id == ThreadRow.active_turn_id).where(
            ThreadRow.id == SandboxOwnershipRow.thread_id,
            ThreadRow.owner_id == SandboxOwnershipRow.owner_id,
            ThreadRow.archived_at.is_(None), TurnRow.thread_id == ThreadRow.id,
            TurnRow.state == TurnState.QUEUED.value, TurnRow.admitted_at.is_(None),
            TurnRow.cancel_requested.is_(False)).exists()
        expedited = ((SandboxOwnershipRow.state == "DELETE_PENDING")
            & (SandboxOwnershipRow.error_code == "sandbox_creation_outcome_unknown")
            & (SandboxOwnershipRow.updated_at <= timestamp - timedelta(seconds=10))
            & waiting)
        async with self.core.transaction() as db:
            rows = (await db.scalars(select(SandboxOwnershipRow).where(
                SandboxOwnershipRow.namespace == self.namespace,
                or_(
                    (SandboxOwnershipRow.state == "RETAINED")
                    & SandboxOwnershipRow.retained_until.is_not(None)
                    & (SandboxOwnershipRow.retained_until <= timestamp),
                    (SandboxOwnershipRow.state == "DELETE_PENDING")
                    & (SandboxOwnershipRow.operation_id == ""),
                    (SandboxOwnershipRow.state == "ABSENT")
                    & (SandboxOwnershipRow.operation_id == "")
                    & SandboxOwnershipRow.capacity_released_at.is_(None),
                ),
                or_(SandboxOwnershipRow.claim_expires_at.is_(None),
                    SandboxOwnershipRow.claim_expires_at <= timestamp),
                or_(SandboxOwnershipRow.next_attempt_at.is_(None),
                    SandboxOwnershipRow.next_attempt_at <= timestamp, expedited))
                .order_by(SandboxOwnershipRow.created_at).limit(limit).with_for_update(
                    of=SandboxOwnershipRow, skip_locked=True))).all()
            for row in rows:
                if row.state == "RETAINED":
                    row.state = "DELETE_PENDING"
                    row.retained_until = None
                row.claim_owner, row.claim_generation = owner, row.claim_generation + 1
                row.claim_expires_at = timestamp + timedelta(seconds=lease_seconds)
                row.updated_at = timestamp
            return [self._view(row) for row in rows]

    async def _claimed(self, db, identity, owner, generation):
        row = await db.get(SandboxOwnershipRow, identity, with_for_update=True)
        if (row is None or row.namespace != self.namespace or row.claim_owner != owner
                or row.claim_generation != generation or row.claim_expires_at is None
                or utc_datetime(row.claim_expires_at) <= now()):
            raise RuntimeError("stale_sandbox_cleanup_claim")
        return row

    async def confirm_absent(self, identity, owner, generation, *,
                             empty_inventory_at=None, expiry_safety_seconds=0):
        async with self.core.transaction() as db:
            row = await self._claimed(db, identity, owner, generation)
            if row.state not in {"DELETE_PENDING", "ABSENT"}:
                raise RuntimeError("sandbox_cleanup_state_conflict")
            if not row.handle_json:
                turn = await db.get(TurnRow, row.allocation_id)
                lifetime = int(json.loads(row.request_json)["ttl_seconds"])
                if (empty_inventory_at is None or expiry_safety_seconds <= 0 or turn is None
                        or turn.thread_id != row.thread_id
                        or turn.state not in {TurnState.FAILED.value, TurnState.CANCELLED.value}
                        or turn.runtime_execution_id):
                    raise RuntimeError("sandbox_absence_not_proven")
                # Terminalization is later than dispatch. Use both timestamps to
                # keep the bound conservative if this allocation ID was reused.
                settled_at = max(utc_datetime(row.created_at), utc_datetime(turn.updated_at))
                if empty_inventory_at < settled_at + timedelta(seconds=lifetime + expiry_safety_seconds):
                    raise RuntimeError("sandbox_absence_not_proven")
            row.state, row.absent_confirmed_at, row.updated_at = "ABSENT", row.absent_confirmed_at or now(), now()
            row.retained_until = None

    async def confirm_capacity_released(self, identity, owner, generation):
        async with self.core.transaction() as db:
            row = await self._claimed(db, identity, owner, generation)
            if row.state != "ABSENT" or row.absent_confirmed_at is None:
                raise RuntimeError("sandbox_absence_not_proven")
            timestamp=now()
            row.state, row.capacity_released_at, row.updated_at = "RELEASED", timestamp, timestamp
            row.error_code = ""
            row.claim_owner, row.claim_expires_at = "", None
            row.retained_until, row.next_attempt_at = None, None
            if row.handle_json:
                await self.core._record_usage_locked(db,idempotency_key=self._usage_identity(row),
                    owner_id=row.owner_id,thread_id=row.thread_id,turn_id="",job_id="",
                    kind="sandbox_seconds",amount=max(0,int((timestamp-
                        utc_datetime(row.created_at)).total_seconds())),unit="second",
                    source="sandbox")

    async def renew_cleanup(self, identity, owner, generation, lease_seconds=30):
        async with self.core.transaction() as db:
            row = await self._claimed(db, identity, owner, generation)
            row.claim_expires_at = now() + timedelta(seconds=lease_seconds)

    async def defer_cleanup(self, identity, owner, generation, error_code):
        allowed = {"sandbox_backend_unavailable", "sandbox_creation_outcome_unknown", "sandbox_still_present",
                   "sandbox_cleanup_failed", "sandbox_cleanup_interrupted"}
        if error_code not in allowed:
            raise ValueError("sandbox_cleanup_error_invalid")
        async with self.core.transaction() as db:
            row = await self._claimed(db, identity, owner, generation)
            row.attempts += 1
            row.error_code = error_code
            row.next_attempt_at = now() + timedelta(seconds=min(60, 2 ** min(row.attempts, 6)))
            row.claim_owner, row.claim_expires_at = "", None
            row.updated_at = now()

    async def capacity_obligations(self):
        async with self.core.connections() as db:
            rows = (await db.scalars(select(SandboxOwnershipRow).where(
                SandboxOwnershipRow.namespace == self.namespace, SandboxOwnershipRow.state != "RELEASED"))).all()
            return [{"provider": row.provider, "allocation_id": row.allocation_id, "profile_key": row.profile_key}
                    for row in rows]
