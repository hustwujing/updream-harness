import asyncio
from datetime import timedelta
import os
from types import SimpleNamespace

import pytest
from sqlalchemy import select,update

from sandbox_harness.common.catalog.catalog import HarnessCatalog
from sandbox_harness.common.contracts.domain import Harness, ThreadCreate, TurnCreate, TurnState, now
from sandbox_harness.common.contracts.sandbox_contracts import SandboxCreateRequest
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.db.domain_database import DomainIdentity
from sandbox_harness.common.db.models import ThreadRow, TurnRow, canonical_digest
from sandbox_harness.common.db.turn_admission import choose_priority
from sandbox_harness.common.db.ownership_models import SandboxOwnershipRow
from sandbox_harness.common.db.turn_admission_migration import migrate_turn_admission, previous_admission_shape
from sandbox_harness.common.sandbox.sandbox import FakeSandboxBackend


async def make_turn(store, owner, *, priority=None, thread=None):
    profile = HarnessCatalog().resolve("codex", "gpt-5.6", "standard")
    if thread is None:
        thread = await store.create_thread(ThreadCreate(harness=Harness.CODEX, model=profile.model),
                                           profile, owner)
        if priority is not None:
            await store.set_thread_priority(thread.id, priority)
    from uuid import uuid4
    turn, _, _ = await store.create_turn(thread.id, TurnCreate(message="work",
        delivery_mode="queue", idempotency_key=uuid4().hex), profile, owner)
    return thread, turn


def test_lottery_uses_available_weights_and_oldest_overdue(monkeypatch):
    timestamp = now()
    low = SimpleNamespace(id="low", priority=1, created_at=timestamp)
    high = SimpleNamespace(id="high", priority=3, created_at=timestamp)
    for ticket, winner in enumerate(["low", "high", "high", "high"]):
        def draw(total):
            assert total == 4
            return ticket
        monkeypatch.setattr("sandbox_harness.common.db.turn_admission.randrange", draw)
        assert choose_priority([low, high], timestamp - timedelta(seconds=120)) == winner
    low.created_at -= timedelta(seconds=121)
    assert choose_priority([low, high], timestamp - timedelta(seconds=120)) == "low"


async def test_thread_priority_update_advances_generic_audit_timestamp(tmp_path):
    store=CoreRepository("sqlite+aiosqlite:///"+str(tmp_path/"audit.db"),
        namespace="turn-admission-test")
    await store.initialize()
    try:
        profile=HarnessCatalog().resolve("codex","gpt-5.6","standard")
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model),
            profile,"owner")
        old=now()-timedelta(days=1)
        async with store.transaction() as db:
            await db.execute(update(ThreadRow).where(ThreadRow.id==thread.id).values(updated_at=old))
        await store.set_thread_priority(thread.id,3)
        async with store.connections() as db:
            changed=await db.scalar(select(ThreadRow).where(ThreadRow.id==thread.id))
        assert changed.priority==3 and changed.updated_at.date()>old.date()
    finally:await store.close()


@pytest.mark.parametrize("postgres", [False, True])
async def test_one_durable_slot_across_replicas_with_fifo_and_takeover(tmp_path, monkeypatch, postgres):
    url = os.environ.get("PARALLEL_TEST_TURN_ADMISSION_POSTGRES_URL") if postgres else (
        "sqlite+aiosqlite:///" + str(tmp_path / "turns.db"))
    if not url:
        pytest.skip("disposable Turn admission PostgreSQL database not configured")
    first = CoreRepository(url, namespace="turn-admission-test")
    second = CoreRepository(url, namespace="turn-admission-test")
    await first.initialize()
    settings = dict(owner_limit=1, global_limit=1, priority_levels=3, max_wait_seconds=120,
                    sandbox_limit=1)
    try:
        _, low = await make_turn(first, "owner-low")
        preferred, high = await make_turn(first, "owner-high", priority=3)
        _, follower = await make_turn(first, "owner-high", thread=preferred)
        monkeypatch.setattr("sandbox_harness.common.db.turn_admission.randrange", lambda total: total - 1)
        winners = await asyncio.wait_for(asyncio.gather(
            first.claim_ready_turn("worker-1", 30, **settings),
            second.claim_ready_turn("worker-2", 30, **settings)), 5)
        assert [value.id for value in winners if value] == [high.id]
        assert (await first.get_turn(low.id)).state == TurnState.QUEUED
        assert (await first.turn_sandbox_allocation_window(low.id))[0] is None
        assert await first.recoverable_turns(only_admitted=True) == []
        assert await first.claim_turn(low.id, "worker-3", 30, require_admission=True) is None

        async with first.transaction() as db:
            await db.execute(update(TurnRow).where(TurnRow.id == high.id)
                .values(lease_expires_at=now() - timedelta(seconds=1)))
        assert [turn.id for turn in await first.recoverable_turns(only_admitted=True)] == [high.id]
        assert await second.claim_ready_turn("worker-3", 30, **settings) is None
        takeover = await second.claim_turn(high.id, "worker-3", 30, require_admission=True)
        assert takeover.recovery_generation == 2
        await second.set_turn_state(high.id, TurnState.COMPLETED, lease_owner="worker-3",
                                    recovery_generation=takeover.recovery_generation)
        assert (await second.claim_next_turn(preferred.id, high.id)).id == follower.id
        assert (await second.claim_ready_turn("worker-3", 30, **settings)).id == follower.id
    finally:
        await first.close()
        await second.close()


async def test_owner_limit_and_sandbox_reservation_filter_candidate_tiers(tmp_path):
    store = CoreRepository("sqlite+aiosqlite:///" + str(tmp_path / "capacity.db"),
                           namespace="turn-admission-test")
    backend = FakeSandboxBackend(namespace=store.sandbox_namespace)
    await store.initialize()
    settings = dict(owner_limit=1, global_limit=3, priority_levels=3, max_wait_seconds=120,
                    sandbox_limit=1)
    try:
        thread, active = await make_turn(store, "owner")
        assert (await store.claim_ready_turn("worker", 30, **settings)).id == active.id
        _, same_owner = await make_turn(store, "owner", priority=3)
        _, other_owner = await make_turn(store, "other-owner")
        assert await store.claim_ready_turn("worker-2", 30, **settings) is None

        profile = backend.legacy_profile(Harness.CODEX, "image")
        other_thread, _ = await make_turn(store, "third-owner")
        unrelated = SandboxCreateRequest(harness=Harness.CODEX, profile=profile, environment={},
            ttl_seconds=300, allocation_id="unrelated")
        with pytest.raises(RuntimeError, match="sandbox_ownership_capacity_wait"):
            await store.ownership.begin_create("third-owner", other_thread.id, unrelated, capacity_limit=1)
        original = SandboxCreateRequest(harness=Harness.CODEX, profile=profile, environment={},
            ttl_seconds=300, allocation_id=active.id)
        allocation = await store.ownership.begin_create("owner", thread.id, original, capacity_limit=1)
        assert await store.claim_ready_turn("worker-2", 30, **settings) is None
        await store.ownership.reject_unstarted_create(allocation)
        settings["sandbox_limit"] = 2
        assert (await store.claim_ready_turn("worker-2", 30, **settings)).id == other_owner.id
        assert (await store.get_turn(same_owner.id)).state == TurnState.QUEUED
    finally:
        await store.close()


@pytest.mark.parametrize("postgres,prequeued", [(False, False), (False, True), (True, False)])
async def test_retiring_thread_accepts_queue_until_release(tmp_path, postgres, prequeued):
    url = os.environ.get("PARALLEL_TEST_CLEANUP_QUEUE_URL") if postgres else (
        "sqlite+aiosqlite:///"+str(tmp_path/"cleanup-blocked.db"))
    if not url:
        pytest.skip("disposable cleanup queue PostgreSQL database not configured")
    store=CoreRepository(url,namespace="turn-admission-cleanup")
    backend=FakeSandboxBackend(namespace=store.sandbox_namespace)
    await store.initialize()
    settings=dict(owner_limit=1,global_limit=1,priority_levels=3,max_wait_seconds=120,
        sandbox_limit=2)
    try:
        profile=HarnessCatalog().resolve("codex","gpt-5.6","standard")
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,
            model=profile.model),profile,"owner")
        first_value=TurnCreate(message="first",delivery_mode="queue",
            idempotency_key="cleanup-first")
        first,_,_=await store.create_turn(thread.id,first_value,profile,"owner")
        value=TurnCreate(message="second",delivery_mode="queue" if prequeued else "start",
                         idempotency_key="cleanup-retry")
        if prequeued:
            second,created,head=await store.create_turn(thread.id,value,profile,"owner")
            assert created and not head
        assert first.admitted_at is None
        claimed=await store.claim_ready_turn("worker",30,**settings)
        assert claimed.admitted_at is not None
        visible=await store.get_turn_for_owner(first.id,"owner")
        assert visible.model_dump(mode="json")["admitted_at"]
        request=SandboxCreateRequest(harness=Harness.CODEX,
            profile=backend.legacy_profile(Harness.CODEX,"image"),environment={},
            ttl_seconds=300,allocation_id=first.id)
        await store.ownership.begin_create("owner",thread.id,request)
        await store.ownership.abandon_unstarted_binding("owner",thread.id,first.id,
            "worker",claimed.recovery_generation)
        await store.set_turn_state(first.id,TurnState.FAILED,
            error_code="sandbox_allocation_timeout",error_detail="unknown create",
            lease_owner="worker",recovery_generation=claimed.recovery_generation)
        advanced=await store.claim_next_turn(thread.id,first.id)
        if prequeued:
            assert advanced.id==second.id
        else:
            assert advanced is None
            second,created,head=await store.create_turn(thread.id,value,profile,"owner")
            assert created and head and second.state==TurnState.QUEUED
        duplicate,created,_=await store.create_turn(thread.id,value,profile,"owner")
        assert duplicate.id==second.id and not created
        _,third=await make_turn(store,"owner",thread=thread)
        _,cancelled=await make_turn(store,"owner",thread=thread)
        assert (await store.request_turn_cancel(cancelled.id)).state==TurnState.CANCELLED
        limits={k:settings[k] for k in ("owner_limit","global_limit","sandbox_limit")}
        assert await store.turn_queue_reasons(thread.id,"owner",[second.id,third.id],**limits)=={
            second.id:"cleanup",third.id:"previous_turn"}
        assert await store.claim_ready_turn("worker",30,**settings) is None
        assert await store.claim_turn(second.id,"recovery",30,require_admission=True) is None
        assert (await store.get_turn(second.id)).admitted_at is None
        # A different conversation can use the only execution slot.
        _,other=await make_turn(store,"owner")
        other_claim=await store.claim_ready_turn("worker",30,**settings)
        assert other_claim.id==other.id
        await store.set_turn_state(other.id,TurnState.COMPLETED,lease_owner="worker",
                                   recovery_generation=other_claim.recovery_generation)
        cleanup,=await store.ownership.claim_retained_cleanup("cleaner")
        claim=(cleanup["id"],"cleaner",cleanup["claim_generation"])
        # Only successful but inconclusive observations can shorten the backoff.
        await store.ownership.defer_cleanup(*claim,"sandbox_creation_outcome_unknown")
        async with store.transaction() as db:
            await db.execute(update(SandboxOwnershipRow).where(SandboxOwnershipRow.id==claim[0])
                .values(next_attempt_at=now()+timedelta(seconds=55)))
        assert not await store.ownership.claim_retained_cleanup("other")
        async with store.transaction() as db:
            await db.execute(update(SandboxOwnershipRow).where(SandboxOwnershipRow.id==claim[0])
                .values(updated_at=now()-timedelta(seconds=11),error_code="sandbox_cleanup_failed"))
        assert not await store.ownership.claim_retained_cleanup("other")
        async with store.transaction() as db:
            await db.execute(update(SandboxOwnershipRow).where(SandboxOwnershipRow.id==claim[0])
                .values(updated_at=now()-timedelta(seconds=11),error_code="sandbox_creation_outcome_unknown"))
        retry,=await store.ownership.claim_retained_cleanup("cleaner")
        claim=(retry["id"],"cleaner",retry["claim_generation"])
        assert not await store.ownership.claim_retained_cleanup("other")
        with pytest.raises(RuntimeError,match="sandbox_absence_not_proven"):
            await store.ownership.confirm_absent(*claim,empty_inventory_at=now(),expiry_safety_seconds=30)
        await store.ownership.confirm_absent(*claim,empty_inventory_at=now()+timedelta(seconds=400),
                                             expiry_safety_seconds=30)
        assert await store.claim_ready_turn("worker",30,**settings) is None
        await store.ownership.confirm_capacity_released(*claim)
        winners=await asyncio.gather(*(store.claim_ready_turn(w,30,**settings) for w in ("a","b")))
        winner,=[v for v in winners if v]
        assert winner.id==second.id
        await store.set_turn_state(second.id,TurnState.COMPLETED,
            lease_owner=("a" if winners[0] else "b"),recovery_generation=winner.recovery_generation)
        assert (await store.claim_next_turn(thread.id,second.id)).id==third.id
        assert (await store.claim_ready_turn("worker",30,**settings)).id==third.id
        assert (await store.get_turn(first.id)).state==TurnState.FAILED
    finally:
        await store.close()


@pytest.mark.parametrize("postgres", [False, True])
async def test_admission_migration_preserves_existing_conversations(tmp_path, postgres):
    url = os.environ.get("PARALLEL_TEST_TURN_MIGRATION_POSTGRES_URL") if postgres else (
        "sqlite+aiosqlite:///" + str(tmp_path / "migration.db"))
    if not url:
        pytest.skip("disposable Turn migration PostgreSQL database not configured")
    store = CoreRepository(url, namespace="turn-admission-migration-test")
    try:
        await store.initialize()
        thread, turn = await make_turn(store, "owner")
        await store.set_owner_turn_priority("owner", 3)
        await store.set_turn_state(turn.id, TurnState.COMPLETED)
        async with store.engine.begin() as db:
            await db.exec_driver_sql("ALTER TABLE threads DROP COLUMN priority")
            await db.exec_driver_sql("ALTER TABLE turns DROP COLUMN admitted_at")
            await db.exec_driver_sql("ALTER TABLE owner_admission DROP COLUMN priority")
            await db.execute(update(DomainIdentity.__table__).values(
                schema_digest=canonical_digest(previous_admission_shape(store))))
        assert await migrate_turn_admission(url) is True
        assert await migrate_turn_admission(url) is False
        await store.initialize()
        async with store.connections() as db:
            assert (await db.get(ThreadRow, thread.id)).priority is None
            assert (await db.get(TurnRow, turn.id)).admitted_at is None
        assert await store.get_owner_turn_priority("owner") == 1
    finally:
        await store.close()


async def test_account_priority_applies_to_queued_turn_and_thread_override_takes_precedence(tmp_path, monkeypatch):
    store = CoreRepository("sqlite+aiosqlite:///" + str(tmp_path / "priority.db"), namespace="priority")
    await store.initialize()
    settings = dict(owner_limit=1, global_limit=3, priority_levels=3, max_wait_seconds=120,
                    sandbox_limit=0)
    try:
        _, guest = await make_turn(store, "guest")
        _, inherited = await make_turn(store, "account")
        _, overridden = await make_turn(store, "account", priority=1)
        assert await store.get_owner_turn_priority("guest") == 1
        await store.set_owner_turn_priority("account", 3)
        weights = []

        def draw(total):
            weights.append(total)
            return total - 1

        monkeypatch.setattr("sandbox_harness.common.db.turn_admission.randrange", draw)
        claimed = await store.claim_ready_turn("worker", 30, **settings)
        assert claimed.id == inherited.id
        assert (await store.get_turn(overridden.id)).state == TurnState.QUEUED
        assert (await store.claim_ready_turn("worker", 30, **settings)).id == guest.id
        await store.set_turn_state(inherited.id, TurnState.COMPLETED,
            lease_owner="worker", recovery_generation=claimed.recovery_generation)
        assert (await store.claim_ready_turn("worker", 30, **settings)).id == overridden.id
        assert weights == [4, 1, 1]
    finally:
        await store.close()


async def test_migration_fault_rolls_back_all_added_columns_and_digest(tmp_path,monkeypatch):
    from sqlalchemy import inspect
    from sandbox_harness.common.db.domain_database import DomainDatabase
    url="sqlite+aiosqlite:///"+str(tmp_path/"partial.db")
    store=CoreRepository(url,namespace="rollback")
    columns=[("threads","priority"),("turns","admitted_at"),("owner_admission","priority")]
    try:
        await store.initialize()
        old_digest=canonical_digest(previous_admission_shape(store))
        async with store.engine.begin() as db:
            for table,column in columns:
                await db.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN {column}")
            await db.execute(update(DomainIdentity.__table__).values(schema_digest=old_digest))
        original=DomainDatabase._check_shape
        def reject_final(database,connection,expected_shape=None):
            if expected_shape is None:
                raise RuntimeError("injected_after_ddl")
            return original(database,connection,expected_shape)
        with monkeypatch.context() as scoped:
            scoped.setattr(DomainDatabase,"_check_shape",reject_final)
            with pytest.raises(RuntimeError,match="injected_after_ddl"):
                await migrate_turn_admission(url)
        async with store.engine.connect() as db:
            for table,column in columns:
                names=await db.run_sync(lambda sync:[x["name"] for x in inspect(sync).get_columns(table)])
                assert column not in names
            assert await db.scalar(select(DomainIdentity.schema_digest))==old_digest
        assert await migrate_turn_admission(url)
    finally:
        await store.close()
