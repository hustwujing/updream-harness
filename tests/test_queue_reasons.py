"""Queue labels and capacity decisions must agree across independent workers."""
import asyncio
import os
import pytest
from sandbox_harness.common.contracts.domain import TurnState
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.db.api_repositories import ApiRepositories
from test_turn_admission import make_turn


async def test_three_parallel_threads_and_fenced_followers(tmp_path):
    url = os.environ.get("PARALLEL_TEST_POSTGRES_URL") or "sqlite+aiosqlite:///"+str(tmp_path/"queue.db")
    store = CoreRepository(url, namespace="queue-test")
    peer = CoreRepository(url, namespace="queue-test")
    await store.initialize()
    limits = dict(owner_limit=3, global_limit=8, sandbox_limit=13)
    async def claim(repo, owner):
        return await repo.claim_ready_turn(owner,60,priority_levels=3,max_wait_seconds=120,**limits)
    try:
        threads = [await make_turn(store, "user") for _ in range(4)]
        thread, first = threads[0]
        _, follower = await make_turn(store, "user", thread=thread)
        waiting, fourth = threads[-1]
        repo = ApiRepositories(None, store, None, None)
        repo.admission_limits = limits
        if url.startswith("postgresql"):
            claims = await asyncio.gather(*(claim(store if i%2 else peer, f"w{i}") for i in range(5)))
        else:
            claims = [await claim(store, f"w{i}") for i in range(5)]
        assert len([t for t in claims if t]) == 3
        assert {t.id for t in claims if t} == {t.id for _,t in threads[:3]}
        [row] = await repo.project_turn_stages(waiting.id,"user")
        assert row.queue_reason=="owner_limit" and row.queue_owner_limit==3
        assert row.model_dump(mode="json")["queue_reason"]=="owner_limit"
        same = await repo.project_turn_stages(thread.id,"user")
        assert next(t for t in same if t.id==follower.id).queue_reason=="previous_turn"
        assert await store.turn_queue_reasons(waiting.id,"other",[fourth.id],**limits)=={}
        other, different = await make_turn(store, "other")
        async def reason(**options):
            return (await store.turn_queue_reasons(other.id,"other",[different.id],
                **{**limits,**options}))[different.id]
        assert await reason()=="dispatch"
        assert await reason(global_limit=3)=="global_limit"
        assert await reason(sandbox_limit=3)=="sandbox_capacity"
        assert (await claim(peer,"other-worker")).id==different.id
        released = next(t for t in claims if t and t.id==first.id)
        await store.set_turn_state(first.id,TurnState.COMPLETED,
            lease_owner=released.lease_owner,recovery_generation=released.recovery_generation)
        [row] = await repo.project_turn_stages(waiting.id,"user")
        assert row.queue_reason=="dispatch"
        assert (await claim(store,"next")).id==fourth.id
    finally:
        await peer.close()
        await store.close()


def test_browser_queue_projection_after_three_claims(tmp_path):
    from fastapi.testclient import TestClient
    from test_job_api import create_app, settings

    cfg=settings(tmp_path)
    assert cfg.turn_owner_concurrency==3
    app=create_app(cfg)
    with TestClient(app) as client:
        app.state.broker._schedule=lambda turn_id:None
        for i in range(4):
            thread=client.post('/api/threads',json={'harness':'codex','model':'gpt-5.6',
                'reasoning_level':'standard','title':f'Queue {i}'}).json()
            path=f"/api/threads/{thread['id']}/turns"
            turn=client.post(path,json={'message':'test','idempotency_key':f'queue-http-{i}'}).json()
        async def claim():
            return await app.state.store.core.claim_ready_turn(
                'worker',60,owner_limit=cfg.turn_owner_concurrency,global_limit=cfg.turn_global_concurrency,
                priority_levels=3,max_wait_seconds=120,sandbox_limit=8)
        for _ in range(3):
            assert client.portal.call(claim)
        assert client.portal.call(claim) is None
        row=client.get(path+'?overview=true&window=10').json()['turns'][0]
        assert row['queue_reason']=='owner_limit' and row['queue_owner_limit']==3
        direct='/api/turns/'+turn['id']
        assert client.get(direct).json()['queue_reason']=='owner_limit'
        client.cookies.clear()
        assert client.get(direct).status_code==404
