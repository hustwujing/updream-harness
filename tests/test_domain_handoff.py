from __future__ import annotations

from dataclasses import asdict, replace
from datetime import timedelta
import json
import logging

import pytest
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select,update

from sandbox_harness.common.contracts.domain_commands import DomainCommandContract
from sandbox_harness.common.db.domain_database import DomainDatabase, DomainInbox, DomainOutbox
from sandbox_harness.common.db.models import SiteProjectRow
from sandbox_harness.common.db.models import canonical_digest
from sandbox_harness.common.contracts.domain import now
import sandbox_harness.common.observability.observability as obs


def telemetry_rows(value):
    assert value.flush(5)
    return [json.loads(line) for path in value.sink.root.glob("*.telemetry.jsonl")
        for line in path.read_text().splitlines()]


async def setup_pair(tmp_path):
    from sandbox_harness.common.db.handoff import DomainHandoff
    core = DomainDatabase("core", "sqlite+aiosqlite:///" + str(tmp_path / "core.db"))
    sites = DomainDatabase("sites", "sqlite+aiosqlite:///" + str(tmp_path / "sites.db"))
    await core.initialize()
    await sites.initialize()

    async def create_site(session, envelope):
        if await session.get(SiteProjectRow,envelope.aggregate_id) is None:
            session.add(SiteProjectRow(id=envelope.aggregate_id, owner_id=envelope.owner_id,
                thread_id="thread", slug=envelope.aggregate_id, name="site", current_version_id="",
                created_at=now(), updated_at=now()))
        await session.flush()
        return {"project_id": envelope.aggregate_id}

    class SiteCommand(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        title: str = ""

    class SiteCreated(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        project_id: str

    class SiteRenamed(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        renamed: bool

    contracts = {
        "create_site": DomainCommandContract(
            "create_site", "core", ("sites",), SiteCommand, SiteCreated),
        "rename": DomainCommandContract(
            "rename", "core", ("sites",), SiteCommand, SiteRenamed),
    }
    return (core, sites, DomainHandoff(core, {}, contracts=contracts),
            DomainHandoff(sites, {"create_site": create_site}, contracts=contracts))


async def enqueue(core, sender, command="command-1", aggregate="project"):
    async with core.transaction() as session:
        return await sender.enqueue(session, command_id=command, target="sites", kind="create_site",
            aggregate_id=aggregate, owner_id="owner", generation=1, payload={"title": "site"})


async def test_lost_reply_and_process_restart_deduplicate_committed_effect(tmp_path):
    from sandbox_harness.common.db.handoff import DomainHandoff
    core, sites, sender, receiver = await setup_pair(tmp_path)
    try:
        envelope = await enqueue(core, sender)
        receipt = await receiver.receive(envelope)
        # Process died after target commit, before acknowledgement in core.
        receiver = DomainHandoff(sites, receiver.handlers, contracts=receiver.contracts)
        sender = DomainHandoff(core, {}, contracts=sender.contracts)
        assert await receiver.receive(envelope) == receipt
        assert (await sender.relay({"sites": receiver})).delivered == 1
        assert (await sender.relay({"sites": receiver})).delivered == 0
        async with sites.transaction() as session:
            assert await session.scalar(select(func.count()).select_from(SiteProjectRow)) == 1
            assert await session.scalar(select(func.count()).select_from(DomainInbox)) == 1
        async with core.transaction() as session:
            row = await session.get(DomainOutbox, envelope.command_id)
            assert row.state == "acknowledged"
    finally:
        await core.close()
        await sites.close()


async def test_receipt_retention_deletes_ack_before_older_inbox(tmp_path):
    core,sites,sender,receiver=await setup_pair(tmp_path)
    try:
        envelope=await enqueue(core,sender)
        assert (await sender.relay({"sites":receiver})).delivered==1
        timestamp=now()
        async with core.transaction() as session:
            await session.execute(update(DomainOutbox).values(
                created_at=timestamp-timedelta(days=8)))
        async with sites.transaction() as session:
            await session.execute(update(DomainInbox).values(
                created_at=timestamp-timedelta(days=15)))
        result=await sender.prune_receipts(outbox_before=timestamp-timedelta(days=7),
            inbox_before=timestamp-timedelta(days=14),limit=10)
        assert (result["outbox"],result["inbox"])==(1,0)
        result=await receiver.prune_receipts(outbox_before=timestamp-timedelta(days=7),
            inbox_before=timestamp-timedelta(days=14),limit=10)
        assert (result["outbox"],result["inbox"])==(0,0)
        second=await enqueue(core,sender,command="command-2",aggregate="project")
        assert (await sender.relay({"sites":receiver})).delivered==1
        async with sites.transaction() as session:
            await session.execute(update(DomainInbox).values(
                created_at=timestamp-timedelta(days=15)))
        result=await receiver.prune_receipts(outbox_before=timestamp-timedelta(days=7),
            inbox_before=timestamp-timedelta(days=14),limit=10)
        assert (result["outbox"],result["inbox"])==(0,1)
        async with sites.connections() as session:
            remaining=await session.scalar(select(func.count()).select_from(DomainInbox))
        assert remaining==1 and second.sequence==2
    finally:
        await core.close();await sites.close()


async def test_persisted_envelope_links_receive_after_restart(tmp_path,monkeypatch):
    from sandbox_harness.common.db.handoff import DomainHandoff, Envelope
    core, sites, sender, receiver = await setup_pair(tmp_path)
    telemetry=obs.Telemetry("handoff-test",tmp_path/"logs")
    monkeypatch.setattr(obs,"_PROVIDER",telemetry.provider)
    monkeypatch.setattr(obs,"_TELEMETRY",telemetry)
    root=logging.getLogger();old_level=root.level;root.setLevel(logging.INFO);root.addHandler(telemetry.handler)
    try:
        with obs.operation("test.handoff.producer",new_trace=True):
            expected=obs.carrier()["traceparent"]
            envelope=await enqueue(core,sender)
        async with core.connections() as session:
            stored=await session.get(DomainOutbox,envelope.command_id)
            restored=Envelope(**json.loads(stored.envelope_json))
        assert restored.traceparent==expected
        assert restored.digest==stored.digest==envelope.digest
        legacy=asdict(restored);legacy.pop("traceparent")
        assert replace(restored,traceparent="").digest==canonical_digest(legacy)

        # A retry may run in another trace but must retain the first durable context.
        with obs.operation("test.handoff.retry",new_trace=True):
            assert await enqueue(core,sender)==envelope

        receiver=DomainHandoff(sites,receiver.handlers,contracts=receiver.contracts)
        await receiver.receive(restored)
        receive=next(row for row in telemetry_rows(telemetry)
            if row["signal"]=="span" and row["event_name"]=="domain.handoff.receive")
        assert receive["trace_id"]!=expected.split("-")[1]
        assert receive["links"]==[{
            "trace_id":expected.split("-")[1],"span_id":expected.split("-")[2]}]
        with pytest.raises(ValueError,match="handoff_traceparent_invalid"):
            replace(restored,traceparent="invalid").validate()
    finally:
        root.removeHandler(telemetry.handler);root.setLevel(old_level);telemetry.close()
        await core.close();await sites.close()


async def test_source_rollback_does_not_leak_command(tmp_path):
    core, sites, sender, receiver = await setup_pair(tmp_path)
    try:
        with pytest.raises(RuntimeError, match="injected"):
            async with core.transaction() as session:
                await sender.enqueue(session, command_id="rollback", target="sites", kind="create_site",
                    aggregate_id="project", owner_id="owner", generation=1, payload={})
                raise RuntimeError("injected")
        assert (await sender.relay({"sites": receiver})).delivered == 0
    finally:
        await core.close()
        await sites.close()


async def test_target_failure_rolls_back_effect_and_receipt(tmp_path):
    core, sites, sender, receiver = await setup_pair(tmp_path)
    try:
        envelope = await enqueue(core, sender)
        good = receiver.handlers["create_site"]

        async def failed(session, envelope):
            await good(session, envelope)
            raise RuntimeError("injected")

        receiver.handlers["create_site"] = failed
        with pytest.raises(RuntimeError, match="injected"):
            await receiver.receive(envelope)
        async with sites.transaction() as session:
            assert await session.scalar(select(func.count()).select_from(SiteProjectRow)) == 0
            assert await session.scalar(select(func.count()).select_from(DomainInbox)) == 0
        receiver.handlers["create_site"] = good
        assert (await sender.relay({"sites": receiver})).delivered == 1
    finally:
        await core.close()
        await sites.close()


async def test_conflicting_retry_and_wrong_target_are_rejected(tmp_path):
    core, sites, sender, receiver = await setup_pair(tmp_path)
    try:
        envelope = await enqueue(core, sender)
        assert await enqueue(core, sender) == envelope
        await receiver.receive(envelope)
        with pytest.raises(ValueError, match="handoff_identity_conflict"):
            await enqueue(core, sender, aggregate="different")
        with pytest.raises(ValueError, match="handoff_identity_conflict"):
            await receiver.receive(replace(envelope, owner_id="different"))
        with pytest.raises(ValueError, match="handoff_target_mismatch"):
            await sender.receive(envelope)
        with pytest.raises(ValueError, match="handoff_receipt_mismatch"):
            await sender.acknowledge(envelope.command_id, {"digest": "wrong"})
    finally:
        await core.close()
        await sites.close()


async def test_stream_order_survives_reordered_delivery(tmp_path):
    core, sites, sender, receiver = await setup_pair(tmp_path)
    try:
        first = await enqueue(core, sender)
        async with core.transaction() as session:
            second = await sender.enqueue(session, command_id="second", target="sites", kind="rename",
                aggregate_id="project", owner_id="owner", generation=1, payload={"title": "second"})

        async def rename(session, envelope):
            row = await session.get(SiteProjectRow, envelope.aggregate_id)
            row.name = envelope.payload["title"]
            return {"renamed": True}

        receiver.handlers["rename"] = rename
        with pytest.raises(ValueError, match="handoff_sequence_gap"):
            await receiver.receive(second)
        await receiver.receive(first)
        await receiver.receive(second)
        await receiver.receive(first)
        async with sites.transaction() as session:
            assert (await session.get(SiteProjectRow, "project" )).name == "second"
    finally:
        await core.close()
        await sites.close()


async def test_failed_stream_does_not_block_other_work(tmp_path):
    core, sites, sender, receiver = await setup_pair(tmp_path)
    try:
        await enqueue(core, sender, command="bad", aggregate="bad-project")
        await enqueue(core, sender, command="good", aggregate="good-project")
        original = receiver.handlers["create_site"]

        async def handler(session, envelope):
            if envelope.aggregate_id == "bad-project":
                raise ConnectionError("injected")
            return await original(session, envelope)

        receiver.handlers["create_site"] = handler
        result = await sender.relay({"sites": receiver})
        assert result.delivered == 1 and len(result.failures) == 1
        async with sites.transaction() as session:
            assert await session.get(SiteProjectRow, "good-project") is not None
            assert await session.get(SiteProjectRow, "bad-project") is None
        # Backoff on the failed stream also prevents starving newer work.
        await enqueue(core, sender, command="good-next", aggregate="next-project")
        assert (await sender.relay({"sites": receiver}, limit=1)).delivered == 1
    finally:
        await core.close()
        await sites.close()


async def test_deterministic_handler_failure_is_terminal_on_first_attempt(tmp_path):
    core, sites, sender, receiver = await setup_pair(tmp_path)
    calls = 0

    async def invalid(session, envelope):
        nonlocal calls
        calls += 1
        raise ValueError("deterministic_bug_detail_must_not_be_stored")

    receiver.handlers["create_site"] = invalid
    try:
        envelope = await enqueue(core, sender)
        result = await sender.relay({"sites": receiver})
        assert result.delivered == 0
        assert [(value.error_code, value.terminal) for value in result.failures] == [
            ("handoff_program_failure", True)]
        assert (await sender.relay({"sites": receiver})).delivered == 0
        assert calls == 1
        async with core.connections() as session:
            row = await session.get(DomainOutbox, envelope.command_id)
            assert (row.state, row.attempts, row.error_code, row.next_attempt_at) == (
                "failed", 1, "handoff_program_failure", None)
            assert "deterministic_bug_detail" not in row.envelope_json
    finally:
        await core.close()
        await sites.close()


async def test_transient_dependency_wait_can_be_woken_and_delivered(tmp_path):
    core, sites, sender, receiver = await setup_pair(tmp_path)
    original = receiver.handlers["create_site"]
    calls = 0

    async def unavailable(session, envelope):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("private dependency address")
        return await original(session, envelope)

    receiver.handlers["create_site"] = unavailable
    try:
        envelope = await enqueue(core, sender)
        result = await sender.relay({"sites": receiver})
        assert [(value.error_code, value.terminal) for value in result.failures] == [
            ("handoff_dependency_unavailable", False)]
        async with core.connections() as session:
            row = await session.get(DomainOutbox, envelope.command_id)
            assert row.state == "waiting_dependency" and row.next_attempt_at is not None
        assert await sender.wake_dependency("sites") == 1
        assert (await sender.relay({"sites": receiver})).delivered == 1
        assert calls == 2
    finally:
        await core.close()
        await sites.close()


async def test_transient_dependency_retry_budget_is_bounded(tmp_path):
    core, sites, sender, receiver = await setup_pair(tmp_path)
    sender.max_delivery_attempts = 2
    calls = 0

    async def unavailable(session, envelope):
        nonlocal calls
        calls += 1
        raise TimeoutError("private dependency detail")

    receiver.handlers["create_site"] = unavailable
    try:
        envelope = await enqueue(core, sender)
        first = await sender.relay({"sites": receiver})
        assert first.failures[0].terminal is False
        await sender.wake_dependency("sites")
        second = await sender.relay({"sites": receiver})
        assert [(value.error_code, value.terminal) for value in second.failures] == [
            ("handoff_delivery_exhausted", True)]
        await sender.wake_dependency("sites")
        assert (await sender.relay({"sites": receiver})).delivered == 0
        assert calls == 2
        async with core.connections() as session:
            row = await session.get(DomainOutbox, envelope.command_id)
            assert (row.state, row.attempts, row.error_code) == (
                "failed", 2, "handoff_delivery_exhausted")
    finally:
        await core.close()
        await sites.close()


async def test_idle_backlog_sampling_never_postpones_new_work(tmp_path,monkeypatch):
    from sqlalchemy import event
    from types import SimpleNamespace
    import sandbox_harness.common.db.handoff as module
    core,sites,sender,receiver=await setup_pair(tmp_path)
    clock=[1.]
    monkeypatch.setattr(module,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    counts=[]
    def record(conn,cursor,sql,params,context,many):
        if 'GROUP BY' in sql:
            counts.append(1)
    event.listen(core.engine.sync_engine,'before_cursor_execute',record)
    try:
        for _ in range(30):
            assert not (await sender.relay({'sites':receiver})).delivered
        assert len(counts)==1
        await enqueue(core,sender)
        assert (await sender.relay({'sites':receiver})).delivered==1
        clock[0]+=15
        await sender.relay({'sites':receiver})
        assert len(counts)==2
    finally:
        await core.close()
        await sites.close()


async def test_idle_relay_budget_across_authorities(tmp_path, monkeypatch):
    from test_execution_graph import graph_store
    from sqlalchemy import event
    from types import SimpleNamespace
    import sandbox_harness.common.db.handoff as module
    store=await graph_store(tmp_path,'idle')
    monkeypatch.setattr(module,'time',SimpleNamespace(monotonic=lambda:1.0))
    reads=[]
    def observe(conn,cursor,sql,params,context,many):
        if sql.lstrip().upper().startswith('SELECT'):
            reads.append('GROUP BY' in sql)
    for repo in (store.accounts,store.core,store.media,store.sites):
        event.listen(repo.engine.sync_engine,'before_cursor_execute',observe)
    try:
        for _ in range(30):
            await store.relay_pending()
            assert not await store.advance_lifecycle_operations()
        assert sum(reads)==3
        assert len(reads)<=183
    finally:
        await store.close()
