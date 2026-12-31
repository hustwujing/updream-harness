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
        async with store.connections.begin() as db:
            for sequence,job,count in [(242,"",800),(243,"child",7000),(244,"",200)]:
                db.add(ItemRow(id=identifier(),thread_id=thread.id,turn_id=turn.id,sequence=sequence,
                    type=ItemType.PLAN.value,status="in_progress" if sequence==244 else "completed",
                    summary="model",payload_json=json.dumps({"model_request_id":str(sequence),
                        "job_id":job,"output_characters":count,"response_characters":9999}),
                    created_at=now(),updated_at=now()))
        compact=await store.items_after(thread.id,limit=2,owner_id="owner",latest=True,compact=True)
        assert compact[-1].payload["_prior_output_characters"]==800
        assert compact[-1].payload["_prior_response_characters"]==9999
        assert compact[-1].payload["output_characters"]==200
        assert not await store.items_after(thread.id,limit=2,owner_id="other",latest=True,compact=True)
    finally:
        await store.close()


def test_transcript_delta_covers_mutation_removal_and_bounded_replay():
    from sandbox_harness.services.api.app import transcript_delta
    from sandbox_harness.common.contracts.domain import Item
    items=[Item(id=identifier(),thread_id='t',turn_id='u',sequence=i,type=ItemType.AGENT_MESSAGE,
                status='completed',summary='example '*60,created_at=now(),updated_at=now()) for i in range(1,122)]
    initial=transcript_delta(items,'')
    base=','.join(initial['revisions'])
    assert len(base)<4096
    assert transcript_delta(items,base)['rows']==list(range(121))
    edited=items[1].model_copy(update={'summary':'changed'})
    assert transcript_delta([edited,items[-1]],base)['rows']==[edited,120]
    assert transcript_delta(items,base+',bad')['rows']==items
    assert transcript_delta([],base)['rows']==[]


def test_http_delta_payload_budget_and_owner_check(tmp_path):
    from fastapi.testclient import TestClient
    from test_job_api import settings, create_app
    from sqlalchemy import update
    app=create_app(settings(tmp_path))
    with TestClient(app) as client:
        thread=client.post('/api/threads',json={'harness':'codex','model':'gpt-5.6',
            'reasoning_level':'standard','title':'Delta'}).json()
        app.state.broker._schedule=lambda turn_id:None
        turn=client.post(f"/api/threads/{thread['id']}/turns",json={
            'message':'hello','idempotency_key':'navigation-delta'}).json()

        async def seed():
            async with app.state.store.core.connections.begin() as db:
                db.add_all([ItemRow(id=identifier(),thread_id=thread['id'],turn_id=turn['id'],
                    sequence=n,type='tool',status='completed',summary='read',
                    payload_json=json.dumps({'result':'x'*2048}),created_at=now(),updated_at=now())
                    for n in range(2,123)])

        async def change():
            async with app.state.store.core.connections.begin() as db:
                await db.execute(update(ItemRow).where(ItemRow.thread_id==thread['id'],
                    ItemRow.sequence==100).values(summary='changed'))

        client.portal.call(seed)
        path=f"/api/threads/{thread['id']}/items?latest=true&compact=true&limit=121"
        headers={'X-Transcript-Delta':'1'}
        full=client.get(path,headers=headers)
        assert len(full.json()['rows'])==121
        headers['X-Transcript-Base']=','.join(full.json()['revisions'])
        unchanged=client.get(path,headers=headers)
        assert unchanged.json()['rows']==list(range(121))
        client.portal.call(change)
        delta=client.get(path,headers=headers)
        assert [row['summary'] for row in delta.json()['rows'] if isinstance(row,dict)]==['changed']
        print('transcript body bytes full/unchanged/one-change',len(full.content),len(unchanged.content),len(delta.content))
        assert len(delta.content)<len(full.content)//15
        assert isinstance(client.get(path).json(),list)
        client.cookies.clear()
        assert client.get(path,headers=headers).status_code==404


def test_overview_watermark_precedes_reads_and_sections_are_owner_scoped(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from test_job_api import settings,create_app
    from sandbox_harness.common.contracts.domain import EventKind

    app=create_app(settings(tmp_path))
    with TestClient(app) as client:
        app.state.broker._schedule=lambda turn_id:None
        thread=client.post('/api/threads',json={'harness':'codex','model':'gpt-5.6',
            'reasoning_level':'standard','title':'Overview'}).json()
        root='/api/threads/'+thread['id']
        turn=client.post(root+'/turns',json={'message':'hello','idempotency_key':'watermark-test'}).json()
        store=app.state.store
        marker=client.portal.call(store.append_event,turn['id'],EventKind.TEXT_DELTA,{'text':'first'})
        original=store.project_turn_stages
        async def update_during_read(*args):
            await store.append_event(turn['id'],EventKind.TEXT_DELTA,{'text':'concurrent'})
            return await original(*args)
        monkeypatch.setattr(store,'project_turn_stages',update_during_read)
        result=client.get(root+'/turns?overview=true').json()
        assert result['resume']=={'turn_id':turn['id'],'after':marker.sequence}
        assert result['page']['rows'][0]['summary']=='hello'
        later=client.get('/api/turns/'+turn['id']+'/events/history',params={'after':marker.sequence}).json()
        assert later[0]['payload']['text']=='concurrent'
        assert isinstance(client.get(root+'/turns').json(),list)
        assert set(client.get(root+'/workspace/controls').json())=={'files','pause','interactions'}
        panels=client.get(root+'/workspace/panels').json()
        assert set(panels)=={'groups','waits','mediaDrafts','mediaJobs','siteJobs','siteDrafts','sites'}
        async def unavailable(*args):
            raise RuntimeError('private diagnostic')
        monkeypatch.setattr(store,'list_media_jobs',unavailable)
        partial=client.get(root+'/workspace/panels')
        assert set(partial.json())==set(panels)-{'mediaJobs'} and 'private' not in partial.text
        client.cookies.clear()
        for path in ['/turns?overview=true','/workspace/controls','/workspace/panels']:
            assert client.get(root+path).status_code==404


def test_public_assets_skip_session_lookup_only_on_static_reads(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from test_job_api import settings,create_app
    from unittest.mock import AsyncMock

    app=create_app(settings(tmp_path))
    with TestClient(app) as client:
        lookup=AsyncMock(return_value=True)
        monkeypatch.setattr(app.state.store.accounts,"guest_owner_available",lookup)
        for method in ("GET","HEAD"):
            response=client.request(method,"/assets/missing-abcdef.js")
            assert response.status_code==404
            assert response.headers["X-Content-Type-Options"]=="nosniff"
            assert "set-cookie" not in response.headers
        lookup.assert_not_awaited()
        assert client.get("/api/threads").status_code==200
        lookup.assert_awaited_once()
        denied=client.get("/api/threads",headers={"x-updream-ingress":"wj"})
        assert denied.status_code==401


def test_overview_distinguishes_queue_and_scheduler_admission(tmp_path):
    from fastapi.testclient import TestClient
    from test_job_api import settings, create_app

    app = create_app(settings(tmp_path))
    with TestClient(app) as client:
        app.state.broker._schedule = lambda turn_id: None
        thread = client.post('/api/threads', json={
            'harness': 'codex', 'model': 'gpt-5.6', 'reasoning_level': 'standard',
            'title': 'Admission',
        }).json()
        path = f"/api/threads/{thread['id']}/turns"
        turn = client.post(path, json={'message': 'hello', 'idempotency_key': 'admission-test'}).json()
        assert client.get(path + '?overview=true').json()['turns'][0]['admitted_at'] is None

        async def claim():
            return await app.state.store.core.claim_ready_turn(
                'worker', 30, owner_limit=1, global_limit=1,
                priority_levels=3, max_wait_seconds=120, sandbox_limit=2,
            )

        claimed = client.portal.call(claim)
        assert claimed.id == turn['id']
        result = client.get(path + '?overview=true').json()['turns'][0]
        assert result['admitted_at']
        assert result['created_at'].removesuffix('Z') == turn['created_at'].removesuffix('Z')
        assert result['admitted_at'].removesuffix('Z') == claimed.model_dump(mode='json')['admitted_at'].removesuffix('Z')
        client.cookies.clear()
        assert client.get(path + '?overview=true').status_code == 404
