"""Use the same small pages against SQLite and the isolated engineering PostgreSQL."""
import asyncio
import json
import os
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select

from sandbox_harness.common.contracts.domain import TurnState, identifier, now
from sandbox_harness.common.contracts.job_contracts import JobGroupCreate, JobGroupState
from sandbox_harness.common.db import job_terminal
from sandbox_harness.common.db.models import AuthorizationSnapshotRow, JobGroupRow, JobOutboxRow
from sandbox_harness.common.execution.turn_broker import Broker
from test_job_continuation import setup, terminal_group
from test_job_durability_review10 import request
from test_support.legacy_store import Store


def queries(store):
    statements = []

    @event.listens_for(store.engine.sync_engine, "before_cursor_execute")
    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith("SELECT"):
            statements.append(" ".join(statement.split()))

    return statements


async def test_live_notice_pages_with_pending_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr(job_terminal, 'LIVE_NOTICE_PAGE_SIZE', 2)
    store, _, thread, turn = await setup(tmp_path, active_origin=True,
                                         database_url=os.environ.get('PARALLEL_TEST_POSTGRES_URL'))
    try:
        gen = (await store.claim_turn(turn.id, 'worker', 60)).recovery_generation
        await store.set_turn_state(turn.id, TurnState.RUNNING)
        await store.start_runtime_execution(turn.id, 'exec', 'worker', gen, input_id=turn.id)
        for i in range(9):
            await terminal_group(store, thread, turn, f'page{i}')
        stamp = now()
        async with store.connections.begin() as db:
            rows = (await db.scalars(select(JobOutboxRow).where(
                JobOutboxRow.thread_id == thread.id).order_by(JobOutboxRow.id))).all()
            for row in rows:
                row.created_at = stamp
            # A full page of nested results and an already frozen outbox precede the parent.
            for row in rows[:2]:
                group = await db.get(JobGroupRow, row.group_id)
                snapshot = await db.get(AuthorizationSnapshotRow, group.authorization_snapshot_id)
                snapshot.snapshot_json = json.dumps({'parent_job_id': 'p' * 32})
            rows[2].claim_batch_digest = 'a' * 64
            rows[3].result_json = json.dumps([{'large': '大' * 30000}])
            # Fits the SQL byte cap alone, but the envelope would cross it.
            rows[4].result_json = json.dumps(['x' * 63990])
        assert len(rows) == 9
        statements = queries(store)
        args = (turn.id, 'exec', 'worker', gen)
        _, first, cursor = await store.live_job_notices(*args)
        assert cursor and [k for k, _ in first] == ['group-result-' + r.id for r in rows[3:5]]
        assert all('result_available' in body and len(body.encode()) < 512 for _, body in first)
        assert ' LIMIT ' in statements[-2] and 'result_json' not in statements[-2]
        assert 'CASE WHEN' in statements[-1] and ' LIMIT ' in statements[-1]
        assert 'snapshot_json' not in statements[-1].split(' FROM ')[0]
        _, second, _ = await store.live_job_notices(*args, after=cursor)
        assert [k for k, _ in second] == ['group-result-' + r.id for r in rows[5:7]]
        assert await store.live_job_notices(turn.id, 'wrong', 'worker', gen, after=cursor) == ("", [], None)

        # One wake must drain every page without waiting for a runner receipt.
        monkeypatch.setattr(job_terminal, 'LIVE_NOTICE_KEY_PAGE_SIZE', 2)
        wake, stop, drained = asyncio.Event(), asyncio.Event(), asyncio.Event()
        sent = []
        page_calls = []
        lock = asyncio.Lock()
        user_input = []
        delivered_at = []

        async def pending(turn_id):
            return user_input[0] if user_input else None

        async def deliver(value):
            delivered_at.append((len(sent), user_input.pop()))
            return True

        async def read_page(*args, **kwargs):
            page = await original(*args, **kwargs)
            page_calls.append(kwargs['after'])
            if page[2] is None:
                drained.set()
            return page
        original = store.live_job_notices
        monkeypatch.setattr(store, 'live_job_notices', read_page)

        monkeypatch.setattr(store, 'next_pending_input', pending)

        async def append(sandbox, *, input_id, **kwargs):
            sent.append(input_id)
            if len(sent) == 2:
                user_input.append('correction')
            return True

        worker = SimpleNamespace(store=store, leases={turn.id: gen}, instance_id='worker',
                                 runtime=SimpleNamespace(append_input=append), input_lock=lambda _: lock,
                                 try_deliver_input=deliver)
        writer = asyncio.create_task(Broker._forward_live_inputs(worker, turn.id, 'exec', None, wake, stop))
        try:
            for attempt in range(2):
                statements.clear()
                drained.clear()
                wake.set()
                await asyncio.wait_for(drained.wait(), 5)
                assert sent == ['group-result-' + r.id for r in rows[3:]]
                if attempt:
                    # Only the nested groups still require a check, no repeat reads of sent payloads.
                    assert sum('result_json' in q for q in statements) == 1
            assert page_calls.count(None) == 2
            assert delivered_at == [(2, 'correction')]
        finally:
            stop.set()
            wake.set()
            await writer
        assert await store.finish_live_job_notice(*args, rows[3].id)
        assert not await store.finish_live_job_notice(*args, rows[3].id)
        assert (await store.get_job_outbox(rows[4].group_id)).state == 'ready'
    finally:
        await store.close()


async def test_budget_pages_rollback_and_resume(tmp_path, monkeypatch):
    monkeypatch.setattr(job_terminal, 'BUDGET_PAGE_SIZE', 2)
    url = os.environ.get('PARALLEL_TEST_POSTGRES_URL') or 'sqlite+aiosqlite:///' + str(tmp_path/'budget.db')
    store = Store(url)
    await store.initialize()
    try:
        tid = identifier()
        accounts = [await store.configure_budget('owner', tid, f'limit-{i}', limit=20) for i in range(3)]
        groups = []
        for i in range(6):
            group, _ = await store.create_job_group('owner', JobGroupCreate(thread_id=tid,
                origin_turn_id='c' * 32, idempotency_key=f'budget-page-{i}', jobs=[request(f'job{i}')],
                authorization_snapshot={'budget_reservations': [
                    {'account_id': account.id, 'amount': 2} for account in accounts]}))
            groups.append(group.id)
        # Reproduce legacy terminal groups with unreleased holds. Leave one active.
        async with store.connections.begin() as db:
            for i, gid in enumerate(groups[:-1]):
                group = await db.get(JobGroupRow, gid)
                group.state = JobGroupState.CONTINUED.value if i % 2 else JobGroupState.TERMINAL.value
        statements = queries(store)
        released = []
        original = store._release_group_budgets_locked
        async def interrupt(db, gid):
            await original(db, gid)
            released.append(gid)
            if len(released) == 3:
                raise RuntimeError('simulate_restart')
        monkeypatch.setattr(store, '_release_group_budgets_locked', interrupt)
        with pytest.raises(RuntimeError, match='simulate_restart'):
            await store.reconcile_terminal_group_budgets()
        assert released == sorted(groups[:-1])[:3]
        scans = [q for q in statements if ' FROM budget_reservations' in q]
        assert scans and all(' LIMIT ' in q for q in scans)
        for account in accounts:
            assert (await store.get_budget_account(account.id)).reserved == 8
    finally:
        await store.close()

    store = Store(url)
    try:
        if url.startswith('postgresql'):
            peer = Store(url)
            try:
                await asyncio.gather(store.reconcile_terminal_group_budgets(),
                                     peer.reconcile_terminal_group_budgets())
            finally:
                await peer.close()
        else:
            assert await store.reconcile_terminal_group_budgets() == 3
        assert await store.reconcile_terminal_group_budgets() == 0
        for account in accounts:
            assert (await store.get_budget_account(account.id)).reserved == 2
        for gid in groups:
            for reservation in await store.get_budget_reservations_for_group(gid):
                ledger = await store.list_budget_ledger(reservation.id)
                assert reservation.released == (0 if gid == groups[-1] else 2)
                assert sum(r.action == 'release' for r in ledger) == (0 if gid == groups[-1] else 1)
    finally:
        await store.close()
