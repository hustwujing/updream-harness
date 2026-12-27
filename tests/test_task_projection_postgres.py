import asyncio
import os

import pytest

from sandbox_harness.common.catalog.catalog import HarnessCatalog
from sandbox_harness.common.contracts.domain import identifier
from sandbox_harness.common.db.core import CoreRepository


POSTGRES_URL=os.environ.get("PARALLEL_TEST_POSTGRES_URL","")
pytestmark=pytest.mark.skipif(not POSTGRES_URL,reason="PARALLEL_TEST_POSTGRES_URL is not configured")


async def test_projection_dirty_claim_is_single_owner_and_new_generation_survives():
    first=CoreRepository(POSTGRES_URL,namespace="task-projection-postgres")
    second=CoreRepository(POSTGRES_URL,namespace="task-projection-postgres")
    await first.initialize()
    identity=identifier();profile=HarnessCatalog().resolve("codex","gpt-5.6","standard")
    task_id=await first.reserve_internal_task("owner","client",identity,"d"*64,
        profile,"projection-postgres")
    try:
        claims=await asyncio.gather(
            first.claim_internal_task_projections("one",limit=1,lease_seconds=30),
            second.claim_internal_task_projections("two",limit=1,lease_seconds=30))
        rows=[row for group in claims for row in group]
        assert len(rows)==1
        stale=rows[0]
        generation=await second.mark_internal_task_projection(task_id,urgency=0,
            delay_milliseconds=0)
        assert generation==stale["generation"]+1
        assert await first.finish_internal_task_projection(task_id,stale["claim_id"],
            stale["generation"],completed=True)=="updated"
        latest=(await second.claim_internal_task_projections("two",limit=1,
            lease_seconds=30))[0]
        assert latest["generation"]==generation
        assert await second.finish_internal_task_projection(task_id,latest["claim_id"],
            generation,completed=True)=="completed"
    finally:
        await second.close();await first.close()


async def test_projection_lease_recovers_after_pool_disposal():
    from datetime import timedelta
    from sandbox_harness.common.contracts.domain import now
    from sandbox_harness.common.db.models import TaskProjectionDirtyRow
    first = CoreRepository(POSTGRES_URL,namespace='task-projection-postgres')
    second = CoreRepository(POSTGRES_URL,namespace='task-projection-postgres')
    try:
        await first.initialize()
        profile = HarnessCatalog().resolve('codex','gpt-5.6','standard')
        task_id = await first.reserve_internal_task('owner','client',identifier(),'e'*64,
                                                    profile,'projection-recovery')
        old, = await first.claim_internal_task_projections('old',limit=1,lease_seconds=30)
        await first.close()
        assert not await second.claim_internal_task_projections('new',limit=1,lease_seconds=30)
        async with second.transaction() as session:
            row = await session.get(TaskProjectionDirtyRow,task_id,with_for_update=True)
            row.claim_expires_at = now()-timedelta(seconds=1)
        new, = await second.claim_internal_task_projections('new',limit=1,lease_seconds=30)
        assert new['task_id'] == task_id and new['claim_id'] != old['claim_id']
        assert await second.finish_internal_task_projection(task_id,old['claim_id'],
            old['generation'],completed=True) == 'stale'
        assert await second.finish_internal_task_projection(task_id,new['claim_id'],
            new['generation'],completed=True) == 'completed'
    finally:
        await first.close()
        await second.close()
