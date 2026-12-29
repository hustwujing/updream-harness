"""Database-authoritative admission of new Primary Turns."""
from datetime import timedelta
from random import randrange

from sqlalchemy import case, func, or_, select, true

from sandbox_harness.common.contracts.domain import TERMINAL, ThreadControlState, TurnState, TurnView, now
from .models import OwnerAdmissionRow, ThreadControlRow, ThreadRow, TurnRow, utc_datetime
from .ownership_models import SandboxOwnershipRow


def choose_priority(candidates, overdue_at):
    oldest = min(candidates, key=lambda row: (utc_datetime(row.created_at), row.id))
    if utc_datetime(oldest.created_at) <= overdue_at:
        return oldest.id
    ticket = randrange(sum(row.priority for row in candidates))
    for row in candidates:
        if ticket < row.priority:
            return row.id
        ticket -= row.priority
    raise AssertionError("turn_priority_ticket_invalid")



def _occupied_turns():
    # A claimed QUEUED turn already owns a slot, even before RESTORING.
    return select(TurnRow.thread_id).where(
        TurnRow.state.not_in([state.value for state in TERMINAL]),
        or_(TurnRow.admitted_at.is_not(None), TurnRow.state != TurnState.QUEUED.value)).subquery()


class TurnAdmissionTransactions:
    async def turn_queue_reasons(self, thread_id, owner_id, turn_ids, *,
                                 owner_limit, global_limit, sandbox_limit):
        """Read-only admission snapshot. Only the active head can compete for capacity."""
        if not turn_ids:
            return {}
        async with self.connections() as db:
            active = _occupied_turns()
            counts = select(func.count().label("total"),
                func.count().filter(ThreadRow.owner_id == owner_id).label("used")
            ).select_from(active).join(ThreadRow, ThreadRow.id == active.c.thread_id).subquery()
            ownership = self.ownership.live_allocations().where(SandboxOwnershipRow.thread_id == thread_id)
            reusable = ownership.where(SandboxOwnershipRow.state == "RETAINED",
                SandboxOwnershipRow.retained_until > now(), SandboxOwnershipRow.handle_json != "").exists()
            retiring = ownership.where(SandboxOwnershipRow.state.in_(["DELETE_PENDING", "ABSENT"])).exists()
            head = (await db.execute(select(ThreadRow.active_turn_id, ThreadControlRow.state,
                    counts.c.total, counts.c.used, reusable, retiring)
                .select_from(ThreadRow).join(counts, true())
                .outerjoin(ThreadControlRow, ThreadControlRow.thread_id == ThreadRow.id)
                .where(ThreadRow.id == thread_id, ThreadRow.owner_id == owner_id,
                       ThreadRow.archived_at.is_(None)))).one_or_none()
            if not head:
                return {}
            current, control, total, used, can_reuse, cleanup = head
            result = {tid: "previous_turn" for tid in turn_ids if current and tid != current}
            if current not in turn_ids:
                return result
            if control and control != ThreadControlState.RUNNING.value:
                reason = "paused"
            elif cleanup:
                reason = "cleanup"
            elif used >= owner_limit:
                reason = "owner_limit"
            elif total >= global_limit:
                reason = "global_limit"
            elif sandbox_limit and not can_reuse and await self.ownership.occupied_capacity(db) >= sandbox_limit:
                reason = "sandbox_capacity"
            else:
                reason = "dispatch"
            result[current] = reason
            return result

    async def fail_cleanup_blocked_turns(self, *, limit:int=100)->list[str]:
        """Terminalize pre-admission Turns that cannot safely replace a retiring Sandbox."""
        if not 1<=limit<=1000:raise ValueError("turn_cleanup_blocked_limit_invalid")
        async with self.transaction() as db:
            await self.ownership.lock_capacity(db)
            retiring=select(SandboxOwnershipRow.id).where(
                SandboxOwnershipRow.namespace==self.sandbox_namespace,
                SandboxOwnershipRow.thread_id==ThreadRow.id,
                SandboxOwnershipRow.operation_id=="",
                SandboxOwnershipRow.state.in_(["DELETE_PENDING","ABSENT"])).exists()
            threads=list((await db.scalars(select(ThreadRow).where(
                ThreadRow.active_turn_id!="",retiring).order_by(ThreadRow.updated_at)
                .limit(limit).with_for_update(skip_locked=True))).all())
            if not threads:return []
            thread_ids=[row.id for row in threads];timestamp=now()
            turns=list((await db.scalars(select(TurnRow).where(
                TurnRow.thread_id.in_(thread_ids),TurnRow.state==TurnState.QUEUED.value,
                TurnRow.admitted_at.is_(None)).order_by(TurnRow.created_at,TurnRow.id)
                .limit(limit*10).with_for_update(skip_locked=True))).all())
            for row in turns:
                row.state=TurnState.FAILED.value
                row.error_code="sandbox_cleanup_pending"
                row.error_detail="sandbox_cleanup_pending"
                row.updated_at=timestamp
                await self._finish_turn_records(db,row.id)
                if row.task_mode:
                    await self._mark_internal_task_projection(db,row.thread_id,urgency=1)
            failed={row.id for row in turns}
            for thread in threads:
                if thread.active_turn_id in failed:
                    thread.active_turn_id="";thread.updated_at=timestamp
            return [row.id for row in turns]

    async def get_owner_turn_priority(self, owner_id: str) -> int:
        async with self.connections() as db:
            priority = await db.scalar(select(OwnerAdmissionRow.priority).where(
                OwnerAdmissionRow.id == owner_id))
        return priority if priority is not None else 1

    async def set_owner_turn_priority(self, owner_id: str, priority: int) -> None:
        if type(priority) is not int or not 1 <= priority <= 32:
            raise ValueError("turn_priority_invalid")
        async with self.transaction() as db:
            if db.bind.dialect.name == "postgresql":
                from sqlalchemy.dialects.postgresql import insert
            else:
                from sqlalchemy.dialects.sqlite import insert
            values = {"priority": priority, "updated_at": now()}
            await db.execute(insert(OwnerAdmissionRow).values(id=owner_id, **values)
                .on_conflict_do_update(index_elements=[OwnerAdmissionRow.id], set_=values))

    async def set_thread_priority(self, thread_id: str, priority: int) -> str:
        if type(priority) is not int or not 1 <= priority <= 32:
            raise ValueError("turn_priority_invalid")
        async with self.transaction() as db:
            thread = await db.get(ThreadRow, thread_id, with_for_update=True)
            if thread is None:
                raise KeyError("thread_not_found")
            thread.priority = priority
            return thread.active_turn_id

    async def claim_ready_turn(self, owner: str, lease_seconds: int, *, owner_limit: int,
                               global_limit: int, priority_levels: int, max_wait_seconds: int,
                               sandbox_limit: int) -> TurnView | None:
        async with self.transaction() as db:
            await self.ownership.lock_capacity(db)
            timestamp = now()
            active = _occupied_turns()
            if await db.scalar(select(func.count()).select_from(active)) >= global_limit:
                return None
            owner_slots = select(ThreadRow.owner_id, func.count().label("used")).join(
                active, active.c.thread_id == ThreadRow.id).group_by(ThreadRow.owner_id).subquery()
            effective_priority = func.coalesce(ThreadRow.priority, OwnerAdmissionRow.priority, 1)
            priority = case((effective_priority > priority_levels, priority_levels),
                            else_=effective_priority)
            order = (TurnRow.created_at, TurnRow.id)
            paused = select(ThreadControlRow.thread_id).where(
                ThreadControlRow.thread_id == ThreadRow.id,
                ThreadControlRow.state != ThreadControlState.RUNNING.value).exists()
            ownership = self.ownership.live_allocations().where(SandboxOwnershipRow.thread_id == ThreadRow.id)
            retiring = ownership.where(SandboxOwnershipRow.state.in_(["DELETE_PENDING", "ABSENT"])).exists()
            ranked = select(TurnRow.id, TurnRow.created_at, priority.label("priority"),
                func.row_number().over(partition_by=priority, order_by=order).label("rank")).join(
                ThreadRow, ThreadRow.active_turn_id == TurnRow.id).outerjoin(
                OwnerAdmissionRow, OwnerAdmissionRow.id == ThreadRow.owner_id).outerjoin(
                owner_slots, owner_slots.c.owner_id == ThreadRow.owner_id).where(
                TurnRow.state == TurnState.QUEUED.value, TurnRow.admitted_at.is_(None),
                TurnRow.cancel_requested.is_(False), TurnRow.lease_owner == "",
                ThreadRow.archived_at.is_(None), ~paused, ~retiring,
                func.coalesce(owner_slots.c.used, 0) < owner_limit)
            if sandbox_limit and await self.ownership.occupied_capacity(db) >= sandbox_limit:
                reusable = ownership.where(SandboxOwnershipRow.state == "RETAINED",
                    SandboxOwnershipRow.retained_until > timestamp, SandboxOwnershipRow.handle_json != "")
                ranked = ranked.where(reusable.exists())
            ranked = ranked.subquery()
            candidates = (await db.execute(select(ranked.c.id, ranked.c.created_at, ranked.c.priority)
                .where(ranked.c.rank == 1).order_by(ranked.c.priority))).all()
            if not candidates:
                return None
            identity = choose_priority(candidates, timestamp - timedelta(seconds=max_wait_seconds))
            row = await db.get(TurnRow, identity, with_for_update=True)
            if (row is None or row.state != TurnState.QUEUED.value or row.admitted_at is not None
                    or row.cancel_requested or row.lease_owner):
                return None
            thread = await db.get(ThreadRow, row.thread_id, with_for_update=True)
            control = await db.get(ThreadControlRow, row.thread_id)
            if (thread is None or thread.active_turn_id != row.id or thread.archived_at is not None
                    or control and control.state != ThreadControlState.RUNNING.value):
                return None
            row.admitted_at = timestamp
            row.lease_owner = owner
            row.lease_expires_at = timestamp + timedelta(seconds=lease_seconds)
            row.recovery_generation += 1
            row.updated_at = timestamp
            return self.turn_view(row)
