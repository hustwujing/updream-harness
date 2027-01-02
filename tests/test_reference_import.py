"""Real Core artifact acceptance, isolated storage, deterministic source."""
from contextlib import asynccontextmanager
import hashlib
from types import SimpleNamespace

import pytest
from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
from sandbox_harness.common.catalog.reference_client import MemberSelection
from sandbox_harness.common.catalog.reference_import import import_group, import_catalog
from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.execution.job_adapters import JobExecutionContext, PreAcceptFailure
from sandbox_harness.common.jobs.job_coordinator import JobCoordinator
from sandbox_harness.common.storage.objects import ObjectStore
from sandbox_harness.services.job_worker.reference_import import ReferenceImportAdapter
from test_media_job_adapter import setup


class Source:
    data=b'\x89PNG\r\n\x1a\n'+b'x'*120
    enabled=True
    def visible(self,owner):
        return self.enabled and owner=='owner'

    @asynccontextmanager
    async def export(self,request,maximum):
        assert request.owner_id=='owner' and request.member_id=='a'*64
        async def chunks():
            yield self.data
        yield SimpleNamespace(format='png',size=len(self.data)),chunks()


async def test_import_approval_and_workspace_publication(tmp_path):
    store,thread,first,_,_=await setup(tmp_path)
    objects=ObjectStore(tmp_path/'files')
    client=Source()
    selection=MemberSelection(member_id='a'*64,item_id='b'*32,snapshot_id='c'*64,version=1)
    try:
        coordinator=JobCoordinator(store,import_catalog())
        spec=import_group(thread.id,first.origin_turn_id,selection)
        pending=await coordinator.prepare_group('owner',spec)
        assert pending.mode=='draft'
        confirmed=await coordinator.confirm_group(pending.draft.id,'owner')
        attempt,=await store.claim_available_jobs('worker','node',60,limit=1,adapters={'reference.import'})
        job=await store.get_job(confirmed.jobs[0].id)
        context=JobExecutionContext(job=job,request=spec.jobs[0],generation=attempt.generation)
        adapter=ReferenceImportAdapter(Settings(backend='fake',data_root=tmp_path),store,objects,client=client)
        await adapter.preflight(context)
        submitted=await adapter.submit(context)
        status=await adapter.status(context,submitted.external_execution_id)
        result=await adapter.collect(context,submitted.external_execution_id,status)
        assert result['artifacts'][0]['sha256']==hashlib.sha256(client.data).hexdigest()
        assert result['collections'][0]['output_disposition']=='workspace'
        await adapter.collect(context,submitted.external_execution_id,status)
        assert len(await store.list_job_artifacts(job.id))==1
        client.enabled=False
        with pytest.raises(PreAcceptFailure):
            await adapter.preflight(context)
    finally:
        await store.close()


def test_reference_import_via_owned_thread_and_frozen_confirmation(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from test_job_api import create_app,settings
    from sandbox_harness.common.catalog.reference_client import ReferenceClient
    app=create_app(settings(tmp_path))
    with TestClient(app) as http:
        app.state.broker._schedule=lambda _:None
        thread=http.post('/api/threads',json=dict(harness='codex',model='gpt-5.6',reasoning_level='standard',title='test')).json()
        turn=http.post('/api/threads/'+thread['id']+'/turns',json=dict(message='test',idempotency_key='origin-123')).json()
        path='/api/threads/'+thread['id']+'/references/import'
        data=dict(turn_id=turn['id'],snapshot_id='f'*64,item_id='a'*32,member_id='b'*64,version=1)
        assert http.post(path,json=data).status_code==404
        allow=True
        monkeypatch.setattr(ReferenceClient,'admit',lambda self,owner,account_owner:allow)
        async def resolve(self,owner,scope,values):
            return {'media':[{'id':'b'*64,'format':'png','size':5}],'title':'例图'}
        monkeypatch.setattr(ReferenceClient,'resolve',resolve)
        assert http.post(path,json={**data,'member_id':'a'*64}).status_code==409
        assert http.post(path,json={**data,'turn_id':'b'*32}).status_code==404
        draft=http.post(path,json=data).json()['draft']
        assert draft['state']=='AWAITING_CONFIRMATION'
        url='/api/job-group-drafts/'+draft['id']+'/confirm'
        headers={'X-Draft-Version':draft['request_digest']}
        allow=False
        assert http.post(url,headers=headers).status_code==409
        allow=True
        approved=http.post(url,headers=headers)
        assert approved.status_code==200
        assert approved.json()['jobs'][0]['adapter']=='reference.import'


async def test_research_approval_and_budget(tmp_path):
    from sandbox_harness.common.catalog.reference_client import ResearchQuery
    from sandbox_harness.common.catalog.reference_import import prepare_research
    from sandbox_harness.services.job_worker.reference_import import ResearchAdapter
    from sandbox_harness.common.execution.job_worker import JobWorker
    from unittest.mock import AsyncMock
    store,thread,first,_,_=await setup(tmp_path)
    try:
        reader=SimpleNamespace(visible=lambda owner:owner=='owner',switch=ReferenceSwitch(
            reference_search_limit=1,reference_search_backends='web'),research=AsyncMock(return_value=[
                {'url':'https://example.com/','title':'sample'}]))
        coordinator=JobCoordinator(store,import_catalog())
        query=ResearchQuery(query='example',source='web',request_id='d'*32)
        draft=await prepare_research(store,reader,coordinator,'owner',thread.id,first.origin_turn_id,query)
        assert draft.mode=='draft' and not reader.research.called
        jobs=await coordinator.confirm_group(draft.draft.id,'owner')
        job=jobs.jobs[0]
        worker=JobWorker(store,{'reference.discover':ResearchAdapter(store,client=reader)},node_id='node')
        await worker.run_once()
        current=await store.get_job(job.id)
        assert current.state=='SUCCEEDED',current.result
        assert current.result['sources'][0]['title']=='sample'
        reader.research.assert_awaited_once()
        budgets=await store.get_budget_reservations_for_group(job.group_id)
        assert len(budgets)==1 and budgets[0].consumed==1
        duplicate=await prepare_research(store,reader,coordinator,'owner',thread.id,first.origin_turn_id,
            query.model_copy(update={'request_id':'e'*32}))
        with pytest.raises(RuntimeError,match='budget_exhausted'):
            await coordinator.confirm_group(duplicate.draft.id,'owner')
        reader.research.assert_awaited_once()
    finally:
        await store.close()


@pytest.mark.parametrize('error,terminal',[
    ('reference_source_not_connected','FAILED'),('reference_source_rejected','FAILED'),
    ('reference_source_limited','FAILED'),('reference_catalog_unavailable','UNKNOWN'),
    ('reference_result_incomplete','FAILED'),('reference_source_failed','FAILED'),
])
async def test_external_failure_releases_job_without_retry(tmp_path,error,terminal):
    from unittest.mock import AsyncMock
    from sandbox_harness.common.catalog.reference_client import ReferenceUnavailable, ResearchQuery
    from sandbox_harness.common.catalog.reference_import import prepare_research
    from sandbox_harness.services.job_worker.reference_import import ResearchAdapter
    from sandbox_harness.common.execution.job_worker import JobWorker
    store,thread,first,_,_=await setup(tmp_path)
    try:
        reader=SimpleNamespace(visible=lambda _:True,switch=ReferenceSwitch(reference_search_limit=3,reference_search_backends='web'),
            research=AsyncMock(side_effect=[ReferenceUnavailable(error),[]]))
        coordinator=JobCoordinator(store,import_catalog())
        worker=JobWorker(store,{'reference.discover':ResearchAdapter(store,client=reader)},
                         concurrency=1,node_id='node')
        for name,expected in [('c',terminal),('d','SUCCEEDED')]:
            query=ResearchQuery(query='test',source='web',request_id=name*32)
            draft=await prepare_research(store,reader,coordinator,'owner',thread.id,first.origin_turn_id,query)
            group=await coordinator.confirm_group(draft.draft.id,'owner')
            await worker.run_once()
            terminal_job=await store.get_job(group.jobs[0].id)
            assert terminal_job.state==expected
            if name=='c':
                from sandbox_harness.common.contracts.public_errors import public_job_view
                result=public_job_view(terminal_job)['result']
                assert result['error_code']=={
                    'reference_source_limited':'reference_rate_limited',
                    'reference_catalog_unavailable':'submission_outcome_unknown',
                }.get(error,error)
                assert result['error_message'] and result['error_guidance'] and result['troubleshooting_id']
                assert result['side_effect_state']==('unknown' if expected=='UNKNOWN' else
                    'accepted' if error in ('reference_result_incomplete','reference_source_failed') else 'none')
            if name=='c' and error=='reference_result_incomplete':
                assert terminal_job.result['error_code']=='reference_result_incomplete'
                from sqlalchemy import select
                from sandbox_harness.common.db.models import JobAttemptRow
                async with store.connections() as db:
                    attempt=(await db.scalars(select(JobAttemptRow).where(
                        JobAttemptRow.job_id==terminal_job.id))).one()
                    assert attempt.external_execution_id==terminal_job.id
                account,=await store.get_budget_reservations_for_group(group.group.id)
                assert account.consumed==1
        assert reader.research.await_count==2
    finally:
        await store.close()


@pytest.mark.parametrize('error,code,retry',[
    ('reference_cursor_stale','reference_cursor_stale',False),
    ('reference_invalid_receipt','reference_invalid_receipt',False),
    ('reference_scope_denied','reference_source_disabled',False),
    ('reference_export_unavailable','reference_export_unavailable',True),
])
async def test_import_collection_error_never_creates_a_new_job(tmp_path,error,code,retry):
    from sandbox_harness.common.catalog.reference_client import ReferenceUnavailable
    from sandbox_harness.common.execution.job_adapters import ExternalJobFailure
    store,thread,first,_,_=await setup(tmp_path)
    class Missing(Source):
        @asynccontextmanager
        async def export(self,request,maximum):
            raise ReferenceUnavailable(error)
            yield
    try:
        selection=MemberSelection(member_id='a'*64,item_id='b'*32,snapshot_id='c'*64,version=1)
        request=import_group(thread.id,first.origin_turn_id,selection).jobs[0]
        context=JobExecutionContext(job=first,request=request,generation=1)
        adapter=ReferenceImportAdapter(Settings(backend='fake',data_root=tmp_path),
            store,ObjectStore(tmp_path/'objects'),client=Missing())
        handle = await adapter.submit(context)
        status = await adapter.status(context,handle.external_execution_id)
        with pytest.raises(ExternalJobFailure) as failed:
            await adapter.collect(context,handle.external_execution_id,status)
        result=failed.value.result
        assert result['error_code']==code and result['failed_phase']=='collection'
        assert result['retryable'] is retry
        assert result['retry_class']==('collect_same_execution' if retry else 'none')
        assert not await store.list_job_artifacts(first.id)
    finally:
        await store.close()
