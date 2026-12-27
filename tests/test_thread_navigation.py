import json
import os

import pytest
from sandbox_harness.common.catalog.catalog import HarnessCatalog
from sandbox_harness.common.contracts.domain import Harness, ItemType, ThreadCreate, TurnCreate, identifier, now
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.db.models import ItemRow


@pytest.mark.parametrize("postgres",[False,True])
async def test_latest_transcript_pages_and_deferred_tools(tmp_path, postgres):
    url = os.getenv('PARALLEL_TEST_POSTGRES_URL') if postgres else 'sqlite+aiosqlite:///'+str(tmp_path/'nav.db')
    if not url:
        pytest.skip('requires isolated PostgreSQL')
    store=CoreRepository(url,namespace='navigation')
    await store.initialize()
    try:
        profile=HarnessCatalog().resolve('codex','gpt-5.6','standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            title='navigation'),profile,'owner')
        turn,_,_=await store.create_turn(thread.id,TurnCreate(message='start',
            idempotency_key=identifier()),profile,'owner')
        large={'result':'a'*50000}
        async with store.connections.begin() as db:
            for n in range(2,242):
                db.add(ItemRow(id=identifier(),thread_id=thread.id,turn_id=turn.id,sequence=n,
                    type=ItemType.TOOL.value if n!=241 else ItemType.AGENT_MESSAGE.value,
                    status='failed' if n==240 else 'completed',summary='result',
                    payload_json=json.dumps(large if n>=239 else {}),created_at=now(),updated_at=now()))
        page=await store.items_after(thread.id,limit=121,owner_id='owner',latest=True,compact=True)
        assert [row.sequence for row in page]==list(range(121,242))
        assert page[-3].payload=={'_detail_deferred':True}
        assert page[-2].payload==page[-1].payload==large
        older=await store.items_after(thread.id,limit=120,owner_id='owner',latest=True,before=page[0].sequence)
        assert [row.sequence for row in older]==list(range(1,121))
        assert not await store.items_after(thread.id,owner_id='other',latest=True,compact=True)
        full=await store.items_after(thread.id,238,1,'owner')
        assert full[0].payload==large and full[0].id==page[-3].id
    finally:
        await store.close()
