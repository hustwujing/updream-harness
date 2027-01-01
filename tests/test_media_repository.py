import pytest
from sqlalchemy import func, inspect, select
from types import SimpleNamespace

from sandbox_harness.common.db.models import MediaJobOutputRow, MediaJobRow, MediaOutboxRow


def source_payload():
    return {
        "dispatch_id": "dispatch-1", "media_job_id": "media-job", "source_job_id": "source-job",
        "source_generation": 3, "request_digest": "a" * 64, "owner_id": "owner",
        "thread_id": "thread", "kind": "image", "model": "image/model", "provider": "provider",
        "generation_mode": "text_to_image",
        "adapter": "image_api", "execution_mode": "async", "cancellation_mode": "supported",
        "parameters": {"prompt": "opaque"}, "references": [],
        "output_contracts": [{"role": "primary", "mime_patterns": ["image/*"],
                              "max_item_bytes": 1024}],
    }


async def test_media_source_permit_fences_submission_and_recovery(tmp_path):
    from sandbox_harness.common.db.media_repository import MediaRepository
    repository = MediaRepository("sqlite+aiosqlite:///" + str(tmp_path / "media.db"))
    try:
        await repository.initialize()
        first = await repository.accept_source_job(source_payload())
        assert (await repository.accept_source_job(source_payload())).id == first.id
        claimed = (await repository.claim_media_jobs("worker"))[0]
        assert claimed["source_job_id"] == "source-job" and claimed["output_contracts"]
        assert claimed["generation_mode"] == "text_to_image"
        assert not await repository.media_cancel_requested(claimed["id"], "worker", claimed["generation"],
                                                            begin_submission=True)
        with pytest.raises(RuntimeError, match="media_submission_outcome_unknown"):
            await repository.media_cancel_requested(claimed["id"], "worker", claimed["generation"],
                                                    begin_submission=True)
        await repository.record_media_submission_rejection(claimed["id"], "worker", claimed["generation"])
        assert not await repository.media_cancel_requested(claimed["id"], "worker", claimed["generation"],
                                                            begin_submission=True)
    finally:
        await repository.close()


async def test_late_unknown_claim_is_due_bounded_disabled_and_fenced(tmp_path):
    from datetime import timedelta
    from sqlalchemy import update
    from sandbox_harness.common.contracts.domain import now
    from sandbox_harness.common.db.media_repository import MediaRepository
    repository=MediaRepository('sqlite+aiosqlite:///'+str(tmp_path/'late-media.db'))
    try:
        await repository.initialize();await repository.accept_source_job(source_payload())
        job=(await repository.claim_media_jobs('original'))[0]
        await repository.update_media_job(job['id'],'original',job['generation'],status='unknown',
            error_code='provider_result_unresolved',provider_job_id='accepted-task')
        assert await repository.claim_media_jobs('too-early',reconciliation_interval_seconds=3600)==[]
        async with repository.transaction() as db:
            await db.execute(update(MediaJobRow).where(MediaJobRow.id==job['id']).values(
                updated_at=now()-timedelta(seconds=3601)))
        assert await repository.claim_media_jobs('disabled',reconciliation_interval_seconds=0)==[]
        recovered=(await repository.claim_media_jobs('replacement',reconciliation_interval_seconds=3600))[0]
        assert recovered['provider_job_id']=='accepted-task' and recovered['generation']>job['generation']
        await repository.request_media_refresh(job['id'],'owner')
        async with repository.connections() as db:
            assert (await db.get(MediaJobRow,job['id'])).lease_owner=='replacement'
        assert await repository.claim_media_jobs('competitor')==[]
        with pytest.raises(RuntimeError,match='stale_media_job_lease'):
            await repository.update_media_job(job['id'],'original',job['generation'],status='failed')
    finally:await repository.close()


async def capacity_jobs(repository,count,prefix='capacity'):
    from uuid import uuid4
    for index in range(count):
        identity=prefix+uuid4().hex[:12]+str(index)
        await repository.accept_source_job({**source_payload(),'dispatch_id':identity,
            'media_job_id':identity,'source_job_id':identity})
    return await repository.claim_media_jobs('admission',limit=count)


async def test_provider_slots_include_intents_but_exclude_unknown_and_collection(tmp_path):
    from sandbox_harness.common.db.media_repository import MediaRepository
    from sandbox_harness.common.contracts.media_provider import MediaProviderCapacityWait
    store=MediaRepository('sqlite+aiosqlite:///'+str(tmp_path/'capacity.db'),provider_inflight_limit=2)
    try:
        await store.initialize();jobs=await capacity_jobs(store,3)
        async def requesting(job):
            return await store.update_media_job(job['id'],'admission',job['generation'],
                status='running',phase='requesting')
        await requesting(jobs[0]);await requesting(jobs[1])
        with pytest.raises(MediaProviderCapacityWait):await requesting(jobs[2])
        await store.update_media_job(jobs[0]['id'],'admission',jobs[0]['generation'],status='unknown',
            provider_job_id='original',error_code='provider_result_unresolved')
        await requesting(jobs[2])
        await store.persist_media_provider_result(jobs[1]['id'],'admission',jobs[1]['generation'],
            {'status':'success','provider_job_id':'finished'})
        # Collection is not an upstream running task and must free its slot.
        fourth=(await capacity_jobs(store,1,'extra'))[0]
        await requesting(fourth)
    finally:await store.close()


async def test_unknown_observation_never_consumes_a_provider_slot_or_loses_lease(tmp_path):
    from datetime import timedelta
    from sqlalchemy import update
    from sandbox_harness.common.contracts.domain import now
    from sandbox_harness.common.db.media_repository import MediaRepository
    store=MediaRepository('sqlite+aiosqlite:///'+str(tmp_path/'unknown-capacity.db'),provider_inflight_limit=1)
    try:
        await store.initialize();jobs=await capacity_jobs(store,2)
        await store.update_media_job(jobs[0]['id'],'admission',jobs[0]['generation'],
            status='unknown',provider_job_id='accepted-task',error_code='provider_result_unresolved')
        async with store.transaction() as db:
            await db.execute(update(MediaJobRow).where(MediaJobRow.id==jobs[0]['id']).values(
                updated_at=now()-timedelta(seconds=3601)))
        await store.update_media_job(jobs[1]['id'],'admission',jobs[1]['generation'],
            status='running',phase='requesting')
        observed=(await store.claim_media_jobs('observer'))[0]
        await store.update_media_job(observed['id'],'observer',observed['generation'],
            status='running',phase='provider_polling',provider_job_id='accepted-task')
        async with store.connections() as db:
            row=await db.get(MediaJobRow,observed['id'])
            assert row.status=='unknown' and row.lease_owner=='observer'
            assert row.error_code=='provider_result_unresolved'
        await store.release_media_job_lease(observed['id'],'observer',observed['generation'],
            phase='reconciling_provider',error_code='provider_result_unresolved',retry_after_seconds=3600)
        assert (await store.get_media_job(observed['id'],'owner')).status=='unknown'
    finally:await store.close()


async def test_saturated_worker_queues_new_generation_but_still_polls_accepted_work(tmp_path):
    from sandbox_harness.common.configuration.config import Settings
    from sandbox_harness.common.contracts.media_provider import ProviderResult
    from sandbox_harness.common.db.media_repository import MediaRepository
    from sandbox_harness.common.storage.objects import ObjectStore
    from sandbox_harness.services.media_worker.media_worker import MediaWorker
    class Provider:
        submits=0;polls=0
        async def prepare(self,job):return None
        async def submit(self,job):
            self.submits+=1;raise AssertionError('saturated generation must not submit')
        async def poll(self,job):
            self.polls+=1;return ProviderResult('pending',provider_job_id='accepted-task')
    store=MediaRepository('sqlite+aiosqlite:///'+str(tmp_path/'worker-capacity.db'),provider_inflight_limit=1)
    provider=Provider()
    worker=MediaWorker(Settings(backend='fake',data_root=tmp_path),store,ObjectStore(tmp_path/'objects'),
        None,external_providers={'image_api':provider})
    worker.owner='admission'
    try:
        await store.initialize();jobs=await capacity_jobs(store,2)
        await store.update_media_job(jobs[0]['id'],'admission',jobs[0]['generation'],
            status='running',phase='provider_polling',provider_job_id='accepted-task')
        await worker.process(jobs[1])
        queued=await store.get_media_job(jobs[1]['id'],'owner')
        assert queued.status=='created' and queued.phase=='provider_capacity_wait'
        assert provider.submits==0
        await worker.process({**jobs[0],'status':'running','phase':'provider_polling',
            'provider_job_id':'accepted-task'})
        assert provider.polls==1 and provider.submits==0
    finally:await store.close()


async def test_manual_unknown_refresh_does_not_consume_generation_slot_even_with_auto_disabled(tmp_path):
    from sandbox_harness.common.db.media_repository import MediaRepository
    store=MediaRepository('sqlite+aiosqlite:///'+str(tmp_path/'manual-capacity.db'),provider_inflight_limit=1)
    try:
        await store.initialize();jobs=await capacity_jobs(store,2)
        await store.update_media_job(jobs[0]['id'],'admission',jobs[0]['generation'],status='unknown',
            provider_job_id='accepted-task',error_code='provider_result_unresolved')
        refreshed=await store.request_media_refresh(jobs[0]['id'],'owner')
        assert refreshed.status=='unknown'
        # The only generation slot remains available to a different new task.
        await store.update_media_job(jobs[1]['id'],'admission',jobs[1]['generation'],
            status='running',phase='requesting')
        observed=(await store.claim_media_jobs('manual-observer',reconciliation_interval_seconds=0))[0]
        assert observed['id']==jobs[0]['id'] and observed['provider_job_id']=='accepted-task'
        assert observed['status']=='unknown'
    finally:await store.close()


async def test_postgres_provider_admission_is_global_across_repository_instances(tmp_path):
    import asyncio,os
    from sandbox_harness.common.db.media_repository import MediaRepository
    from sandbox_harness.common.contracts.media_provider import MediaProviderCapacityWait
    url=os.environ.get('MEDIA_INFLIGHT_TEST_POSTGRES_URL')
    if not url:pytest.skip('requires disposable Media PostgreSQL authority')
    first=MediaRepository(url,provider_inflight_limit=2)
    second=MediaRepository(url,provider_inflight_limit=2)
    try:
        await first.initialize();jobs=await capacity_jobs(first,8)
        async def admit(index,job):
            try:
                await (first if index%2 else second).update_media_job(job['id'],'admission',
                    job['generation'],status='running',phase='requesting')
                return True
            except MediaProviderCapacityWait:return False
        admitted=await asyncio.gather(*(admit(index,job) for index,job in enumerate(jobs)))
        assert sum(admitted)==2
        async with second.connections() as db:
            assert await db.scalar(select(func.count()).select_from(MediaJobRow).where(
                MediaJobRow.phase=='requesting'))==2
    finally:await first.close();await second.close()


async def test_late_success_reopens_batch_once_and_preserves_revision_on_retry(tmp_path):
    from datetime import timedelta
    from sandbox_harness.common.contracts.domain import now
    from sandbox_harness.common.db.models import MediaBatchRow,MediaDraftRow
    from sandbox_harness.common.db.media_repository import MediaRepository
    repository=MediaRepository('sqlite+aiosqlite:///'+str(tmp_path/'late-batch.db'))
    try:
        await repository.initialize();await repository.accept_source_job(source_payload())
        timestamp=now()
        async with repository.transaction() as db:
            job=await db.get(MediaJobRow,'media-job');job.source_job_id=None;job.turn_id='turn'
            job.status='unknown';job.error_code='provider_result_unresolved'
            job.provider_job_id='accepted-task';job.updated_at=timestamp-timedelta(seconds=3601)
            draft=await db.get(MediaDraftRow,job.draft_id)
            draft.turn_id='turn'
            db.add(MediaBatchRow(turn_id='turn',thread_id='thread',owner_id='owner',status='continued',
                origin_finished=True,continued_at=timestamp,created_at=timestamp,updated_at=timestamp))
        claimed=(await repository.claim_media_jobs('recovery'))[0]
        await repository.complete_media_job('media-job','recovery',provider_job_id='accepted-task',
            generation=claimed['generation'],outputs=[{'role':'primary','filename':'result.png',
                'object_ref':'sha256:'+'a'*64,'mime':'image/png','size':10}])
        batches=await repository.claim_media_batches('relay')
        assert len(batches)==1 and batches[0]['late_results'] is True
        await repository.finish_media_batch('turn','relay',delivered=False,error='temporary',retry_after_seconds=120)
        async with repository.connections() as db:
            batch=await db.get(MediaBatchRow,'turn')
            assert batch.continued_at is not None
            from sandbox_harness.common.db.models import utc_datetime
            assert 119<=(utc_datetime(batch.lease_expires_at)-now()).total_seconds()<=120
            assert await db.scalar(select(func.count()).select_from(MediaJobOutputRow))==1
            assert await db.scalar(select(func.count()).select_from(MediaOutboxRow))==1
        assert await repository.claim_media_jobs('no-duplicate')==[]
        assert await repository.claim_media_batches('not-due')==[]
    finally:await repository.close()


async def test_media_cancel_command_is_idempotent_and_visible_to_worker(tmp_path):
    from sandbox_harness.common.db.media_repository import MediaRepository
    repository = MediaRepository("sqlite+aiosqlite:///" + str(tmp_path / "media.db"))
    try:
        await repository.initialize()
        await repository.accept_source_job(source_payload())
        await repository.cancel_source_job("dispatch-1", "source-job", 3)
        await repository.cancel_source_job("dispatch-1", "source-job", 3)
        claimed = (await repository.claim_media_jobs("worker"))[0]
        assert claimed["status"] == "cancel_requested"
        assert await repository.media_cancel_requested(claimed["id"], "worker", claimed["generation"])
        with pytest.raises(ValueError, match="media_source_command_conflict"):
            await repository.cancel_source_job("dispatch-1", "source-job", 4)
    finally:
        await repository.close()


async def test_media_completion_is_local_and_publishes_one_receipt(tmp_path):
    from sandbox_harness.common.db.media_repository import MediaRepository
    repository = MediaRepository("sqlite+aiosqlite:///" + str(tmp_path / "media.db"))
    output = {"role": "primary", "filename": "image.png", "object_ref": "sha256:" + "b" * 64,
              "sha256": "b" * 64, "mime": "image/png", "size": 12}
    try:
        await repository.initialize()
        await repository.accept_source_job(source_payload())
        claimed = (await repository.claim_media_jobs("worker"))[0]
        await repository.media_cancel_requested(claimed["id"], "worker", claimed["generation"],
                                                begin_submission=True)
        assert await repository.complete_media_job(claimed["id"], "worker", provider_job_id="provider-job",
                                                   outputs=[output], generation=claimed["generation"])
        async with repository.connections() as session:
            assert await session.scalar(select(func.count()).select_from(MediaJobOutputRow)) == 1
            assert await session.scalar(select(func.count()).select_from(MediaOutboxRow)) == 1
            row = await session.get(MediaJobRow, claimed["id"])
            assert row.status == "succeeded" and row.provider_job_id == "provider-job"
        claimed = await repository.claim_media_outbox(
            "source-relay", source_jobs_only=True)
        assert len(claimed) == 1 and claimed[0]["source_job_id"] == "source-job"
        # Crash after the consumer commits but before the relay records its ACK.
        from datetime import timedelta
        from sandbox_harness.common.contracts.domain import now
        async with repository.transaction() as db:
            row=await db.get(MediaOutboxRow,claimed[0]["outbox_id"])
            row.lease_expires_at=now()-timedelta(seconds=1)
        reclaimed=await repository.claim_media_outbox("replacement",source_jobs_only=True)
        assert len(reclaimed)==1 and reclaimed[0]["outbox_id"]==claimed[0]["outbox_id"]
        assert reclaimed[0]["job_id"]==claimed[0]["job_id"]
        await repository.finish_media_outbox(claimed[0]["outbox_id"], "replacement",
                                             delivered=False, error="source_job_pending",
                                             retry_after_seconds=5)
        assert await repository.claim_media_outbox(
            "source-relay", source_jobs_only=True) == []
        async with repository.engine.connect() as connection:
            tables = await connection.run_sync(lambda value: set(inspect(value).get_table_names()))
        assert not {"jobs", "artifacts", "project_files", "items", "threads"}.intersection(tables)
    finally:
        await repository.close()


async def test_media_authority_delivers_source_terminal_outbox_only_after_core_terminal():
    from sandbox_harness.common.contracts.job_contracts import JobState
    from sandbox_harness.common.jobs.media_authority import MediaAuthorityClient

    class Core:
        state=JobState.WAITING_EXTERNAL
        async def get_job(self,job_id):
            if self.state is None:return None
            return SimpleNamespace(id=job_id,state=self.state)

    class Media:
        def __init__(self):self.finished=[]
        async def claim_media_outbox(self,owner,limit=20,*,source_jobs_only=False):
            assert source_jobs_only
            return [{"outbox_id":"outbox","source_job_id":"source-job"}]
        async def finish_media_outbox(self,outbox_id,owner,*,delivered,error="",
                                      retry_after_seconds=0):
            self.finished.append((delivered,error,retry_after_seconds))

    core=Core();media=Media();authority=MediaAuthorityClient(core,media)
    assert await authority.deliver_terminal_outbox_once("relay")==0
    assert media.finished==[(False,"source_job_pending",5)]
    core.state=None
    assert await authority.deliver_terminal_outbox_once("relay")==0
    assert media.finished[-1]==(False,"source_job_missing",30)
    core.state=JobState.SUCCEEDED
    assert await authority.deliver_terminal_outbox_once("relay")==1
    assert media.finished[-1]==(True,"",0)


def test_media_service_uses_explicit_media_database():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    source = (root / "src/sandbox_harness/services/media_worker/media_service.py").read_text()
    assert 'for_service("media-worker")["media"]' in source
    assert "settings.database_url" not in source
    assert "common.db.store" not in source


async def test_core_media_authority_replays_one_dispatch_and_orders_cancel(tmp_path):
    from sandbox_harness.common.catalog.catalog import HarnessCatalog
    from sandbox_harness.common.contracts.domain import Harness, ThreadCreate, TurnCreate
    from sandbox_harness.common.contracts.job_contracts import (
        JobExpectedOutput, JobGroupCreate, JobKind, JobRequest)
    from sandbox_harness.common.db.core import CoreRepository
    from sandbox_harness.common.db.media_repository import MediaRepository
    from sandbox_harness.common.execution.job_adapters import JobExecutionContext
    from sandbox_harness.common.jobs.media_authority import MediaAuthorityClient
    core = CoreRepository("sqlite+aiosqlite:///" + str(tmp_path / "core.db"), namespace="media-authority")
    media = MediaRepository("sqlite+aiosqlite:///" + str(tmp_path / "media.db"))
    try:
        await core.initialize(); await media.initialize()
        profile = HarnessCatalog().resolve("codex", "gpt-5.6", "standard")
        thread = await core.create_thread(ThreadCreate(harness=Harness.CODEX, model=profile.model, title="media"),
                                          profile, "owner")
        turn, _, _ = await core.create_turn(thread.id, TurnCreate(message="generate",
            idempotency_key="media-authority-turn"), profile, "owner")
        request = JobRequest(local_job_id="image", kind=JobKind.PROVIDER, adapter="image.generate",
            descriptor_id="image.generate", descriptor_version="1", descriptor_digest="c" * 64,
            idempotency_key="media-authority-job", parameters={},
            expected_outputs=(JobExpectedOutput(artifact_role="images", mime_patterns=("image/png",)),))
        _, jobs = await core.create_job_group("owner", JobGroupCreate(thread_id=thread.id,
            origin_turn_id=turn.id, idempotency_key="media-authority-group", jobs=[request]))
        attempt = (await core.claim_available_jobs("worker", "node", 60, limit=1,
                                                  adapters={"image.generate"}))[0]
        await core.mark_job_submission_started(jobs[0].id, "worker", attempt.generation)
        job = await core.get_job(jobs[0].id)
        context = JobExecutionContext(job=job, request=request, generation=attempt.generation)
        validated = SimpleNamespace(kind="image", model="image/model", generation_mode="text_to_image",
            parameters={"prompt":"opaque"},
            references=[], spec=SimpleNamespace(provider="provider", adapter="image_api",
                execution="async", cancellation="supported"))
        authority = MediaAuthorityClient(core, media)
        first = await authority.submit(context, validated)
        second = await authority.submit(context, validated)
        assert first.id == second.id and first.generation_mode == "text_to_image"
        async with media.connections() as session:
            assert await session.scalar(select(func.count()).select_from(MediaJobRow)) == 1
        await core.record_job_acceptance(job.id,"worker",attempt.generation,
            external_execution_id=first.id,receipt={"source_generation":attempt.generation})
        await core.defer_accepted_job(job.id,"worker",attempt.generation)
        await core.request_job_cancel(job.id, "owner")
        replacement=await core.claim_job(job.id,"replacement","node",60)
        context = JobExecutionContext(job=await core.get_job(job.id), request=request,
                                      generation=replacement.generation)
        await authority.cancel(context,source_generation=attempt.generation)
        claimed = (await media.claim_media_jobs("media-worker"))[0]
        assert claimed["status"] == "cancel_requested"
    finally:
        await core.close(); await media.close()


def test_synchronous_cross_domain_clients_never_guess_after_one_relay():
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]
    authority=(root/"src/sandbox_harness/common/jobs/media_authority.py").read_text()
    commands=(root/"src/sandbox_harness/common/db/cross_domain.py").read_text()
    assert "deliver_remote_exact" in authority
    assert "await self.core.relay_remote" not in authority
    assert "return await self.core.deliver_remote_exact" in commands


async def test_media_worker_executes_authorized_source_job_with_media_database_only(tmp_path):
    import hashlib
    from sandbox_harness.common.configuration.config import Settings
    from sandbox_harness.common.contracts.media_provider import DownloadedMedia, ProviderResult
    from sandbox_harness.common.db.media_repository import MediaRepository
    from sandbox_harness.common.storage.objects import ObjectStore
    from sandbox_harness.services.media_worker.media_worker import MediaWorker

    class Provider:
        submissions = 0

        async def prepare(self, job): return None
        async def submit(self, job):
            self.submissions += 1
            return ProviderResult("accepted", provider_job_id="provider-job")
        async def poll(self, job):
            return ProviderResult("success", provider_job_id="provider-job",
                outputs=[{"role":"primary","filename":"result.png","url":"provider://result","kind":"image"}])
        async def cancel(self, job): return ProviderResult("cancelled", provider_job_id="provider-job")
        async def download(self, job, output, *, staging_root, prefix, maximum_bytes):
            data=b"\x89PNG\r\n\x1a\nmedia-repository"
            path=staging_root/(prefix+"result.png");path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
            return DownloadedMedia(path,len(data),hashlib.sha256(data).hexdigest(),"image/png")

    repository = MediaRepository("sqlite+aiosqlite:///" + str(tmp_path / "media.db"))
    objects = ObjectStore(tmp_path / "objects")
    provider = Provider()
    settings = Settings(backend="fake", data_root=tmp_path, media_job_lease_seconds=30)
    worker = MediaWorker(settings, repository, objects, None,
                         external_providers={"image_api":provider})
    try:
        await repository.initialize(); await repository.accept_source_job(source_payload())
        await worker.process((await repository.claim_media_jobs(worker.owner))[0])
        value = await repository.get_media_job("media-job", "owner")
        assert value.status == "succeeded" and provider.submissions == 1
        assert len(value.outputs) == 1 and value.outputs[0].artifact_id == ""
    finally:
        await repository.close()


async def test_direct_failure_continuation_matches_public_media_receipt():
    from audit_error_propagation import continuation, isolated
    fields=await isolated(continuation)
    assert all(fields.values()),fields


async def test_unknown_reconciles_definitive_failure_on_original_handle(tmp_path):
    from sandbox_harness.common.db.media_repository import MediaRepository
    repository=MediaRepository("sqlite+aiosqlite:///"+str(tmp_path/"late-rejection.db"))
    try:
        await repository.initialize()
        await repository.accept_source_job(source_payload())
        job=(await repository.claim_media_jobs("first"))[0]
        await repository.update_media_job(job["id"],"first",job["generation"],status="unknown",
            error_code="provider_result_unresolved",provider_job_id="accepted")
        await repository.request_media_refresh(job["id"],"owner")
        check=(await repository.claim_media_jobs("second"))[0]
        assert check["provider_job_id"]=="accepted"
        await repository.update_media_job(job["id"],"second",check["generation"],
            status="failed",phase="terminal",error_code="provider_content_policy_rejected")
        async with repository.connections() as db:
            row=await db.get(MediaJobRow,job["id"])
            assert row.provider_job_id=="accepted" and row.status=="failed"
            assert row.error_code=="provider_content_policy_rejected"
        assert await repository.claim_media_jobs("third")==[]
    finally:
        await repository.close()


async def test_direct_media_submit_preserves_safe_receipt_and_late_revision():
    from audit_error_propagation import continuation,isolated
    from sandbox_harness.services.platform_worker.platform_service import PlatformWorker
    from unittest.mock import AsyncMock
    import json

    async def probe(repo):
        await continuation(repo)
        worker=object.__new__(PlatformWorker)
        worker.store=SimpleNamespace(media_continuation_group=repo.media_continuation_group,
            get_turn=AsyncMock(return_value=None))
        worker.broker=SimpleNamespace(submit=AsyncMock())
        batch={"thread_id":"thread","turn_id":"turn"}
        view=await repo.get_media_job("media-job","owner")
        for late in (False,True,True):
            await worker._continue_media(dict(batch,late_results=late))
            call=worker.broker.submit.await_args
            assert call.kwargs["internal"] and call.args[0]=="thread"
            message=call.args[1].message
            receipt=json.loads(message.split("Results: ",1)[1])[0]
            for key in ("error_code","error_reason","error_guidance","side_effect_state","troubleshooting_id"):
                assert receipt[key]==getattr(view,key)
            assert "error_detail" not in receipt and receipt["job_id"]==view.id
            if late:
                assert "Respect subsequent user inputs" in message
                assert "Do not resubmit generation" in message
        keys=[c.args[1].idempotency_key for c in worker.broker.submit.await_args_list]
        assert keys[0]!=keys[1]==keys[2]
    await isolated(probe)


async def test_rate_limited_submit_defers_across_worker_restart(tmp_path, monkeypatch):
    from datetime import timedelta
    from sqlalchemy import update
    from sandbox_harness.common.contracts.domain import now
    from sandbox_harness.common.db.media_repository import MediaRepository
    from test_media_worker import worker,Client,Response
    store=MediaRepository('sqlite+aiosqlite:///'+str(tmp_path/'deferred.db'),provider_inflight_limit=1)
    client=Client([Response({'code':1007},429,{'Retry-After':'30'}),Response({},400),Response({},400)])
    async def factory():return client
    try:
        await store.initialize()
        for index in (1,2):
            await store.accept_source_job(dict(source_payload(),dispatch_id='dispatch-'+str(index),
                media_job_id='media-'+str(index),source_job_id='source-'+str(index),
                model='v3.1-20260211',kind='model3d',provider='tripo',adapter='tripo_v3',
                generation_mode='text_to_model',parameters={'prompt':'cube'}))
        first=worker(store);monkeypatch.setattr(first,'_client',factory)
        job,=await store.claim_media_jobs(first.owner,limit=1)
        await first.process(job)
        assert len(client.posts)==1
        second=worker(store);monkeypatch.setattr(second,'_client',factory)
        other,=await store.claim_media_jobs(second.owner,limit=1)
        assert other['id']!=job['id']
        await second.process(other)
        assert len(client.posts)==2
        assert await store.claim_media_jobs(second.owner,limit=1)==[]
        async with store.transaction() as db:
            await db.execute(update(MediaJobRow).where(MediaJobRow.id==job['id']).values(
                lease_expires_at=now()-timedelta(seconds=1)))
        retried,=await store.claim_media_jobs(second.owner,limit=1)
        assert retried['id']==job['id'] and retried['generation']>job['generation']
        await second.process(retried)
        assert len(client.posts)==3
    finally:
        await store.close()
