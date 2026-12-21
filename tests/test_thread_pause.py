import pytest
from sqlalchemy import update

from sandbox_harness.common.catalog.catalog import (HarnessCatalog)
from sandbox_harness.common.contracts.domain import (Harness, PauseParticipantState, ThreadControlState, ThreadCreate, TurnCreate, TurnState)
from sandbox_harness.common.contracts.job_contracts import (JobGroupCreate, JobKind, JobRequest, JobState)
from sandbox_harness.common.execution.job_adapters import (AdapterStatus, AdapterSubmission, BaseJobAdapter)
from sandbox_harness.common.execution.job_worker import (JobWorker)
from test_support.legacy_store import (Store)


async def test_old_primary_generation_cannot_complete_new_owner_pause(tmp_path):
    store,_,thread,turn=await setup(tmp_path)
    try:
        old=await store.claim_turn(turn.id,'old-worker',30)
        await store.set_turn_state(turn.id,TurnState.RUNNING,
            lease_owner='old-worker',recovery_generation=old.recovery_generation)
        await store.release_turn_lease(turn.id,'old-worker',old.recovery_generation)
        current=await store.claim_turn(turn.id,'new-worker',30)
        control=await store.request_thread_pause(thread.id,'owner')
        with pytest.raises(RuntimeError,match='stale_turn_lease'):
            await store.complete_pause_participant(thread.id,control.generation,
                'primary_harness',turn.id,failed=True,
                turn_lease_owner='old-worker',turn_lease_generation=old.recovery_generation)
        participant=await store.get_pause_participant(thread.id,'primary_harness',
            turn.id,control.generation)
        assert participant.state==PauseParticipantState.REQUESTED
        await store.complete_pause_participant(thread.id,control.generation,
            'primary_harness',turn.id,turn_lease_owner='new-worker',
            turn_lease_generation=current.recovery_generation)
        assert (await store.get_pause_participant(thread.id,'primary_harness',
            turn.id,control.generation)).state==PauseParticipantState.PAUSED
    finally:await store.close()


async def test_old_child_generation_cannot_pause_or_remove_new_job_lease(tmp_path):
    from sandbox_harness.common.db.models import JobLeaseRow,JobRow
    from sandbox_harness.common.execution.job_adapters import JobExecutionContext
    store,_,thread,turn=await setup(tmp_path)
    try:
        _,jobs=await store.create_job_group('owner',JobGroupCreate(thread_id=thread.id,
            origin_turn_id=turn.id,idempotency_key='stale-child-pause',
            jobs=(request('agent',JobKind.HARNESS),)))
        job_id=jobs[0].id
        old=await store.claim_job(job_id,'old-worker','node',30)
        await store.mark_job_submission_started(job_id,'old-worker',old.generation)
        await store.record_job_acceptance(job_id,'old-worker',old.generation,
            external_execution_id='accepted-execution',receipt={'sandbox_id':'sandbox'})
        control=await store.request_thread_pause(thread.id,'owner')
        async with store.connections.begin() as db:
            await db.execute(update(JobRow).where(JobRow.id==job_id).values(generation=old.generation+1))
            await db.execute(update(JobLeaseRow).where(JobLeaseRow.job_id==job_id).values(
                worker_id='new-worker',generation=old.generation+1))
        with pytest.raises(RuntimeError,match='stale_job_generation'):
            await store.complete_pause_participant(thread.id,control.generation,
                'child_harness',job_id,failed=True,
                job_lease_owner='old-worker',job_generation=old.generation)
        assert (await store.get_pause_participant(thread.id,'child_harness',job_id,
            control.generation)).state==PauseParticipantState.REQUESTED
        class Adapter:
            called=False
            async def pause(self,*args):
                self.called=True
                return {}
        adapter=Adapter();worker=JobWorker(store,{},node_id='node',worker_id='old-worker')
        context=JobExecutionContext(job=await store.get_job(job_id),
            request=await store.get_job_request(job_id),generation=old.generation)
        with pytest.raises(RuntimeError,match='stale_job_generation'):
            await worker._pause(adapter,context,'accepted-execution',control.generation)
        assert not adapter.called
        async with store.connections() as db:
            lease=await db.get(JobLeaseRow,job_id)
            assert lease.worker_id=='new-worker' and lease.generation==old.generation+1
    finally:await store.close()


async def test_paused_child_cleanup_targets_original_accepted_execution_after_takeover(tmp_path):
    from sandbox_harness.common.execution.job_adapters import JobExecutionContext
    store,_,thread,turn=await setup(tmp_path)
    try:
        _,jobs=await store.create_job_group('owner',JobGroupCreate(thread_id=thread.id,
            origin_turn_id=turn.id,idempotency_key='pause-original-execution',
            jobs=(request('agent',JobKind.HARNESS),)))
        job_id=jobs[0].id
        old=await store.claim_job(job_id,'old-worker','node',30)
        await store.mark_job_submission_started(job_id,'old-worker',old.generation)
        await store.record_job_acceptance(job_id,'old-worker',old.generation,
            external_execution_id='accepted-original',receipt={'sandbox_id':'sandbox-original'})
        await store.defer_accepted_job(job_id,'old-worker',old.generation)
        current=await store.claim_job(job_id,'new-worker','node',30)
        control=await store.request_thread_pause(thread.id,'owner')
        class Adapter:
            async def pause(self,*args):return {'checkpoint_ref':'sha256:'+'a'*64}
        worker=JobWorker(store,{},node_id='node',worker_id='new-worker')
        context=JobExecutionContext(job=await store.get_job(job_id),
            request=await store.get_job_request(job_id),generation=current.generation,
            previous_external_execution_id='accepted-original',
            previous_acceptance_receipt={'sandbox_id':'sandbox-original'})
        await worker._pause(Adapter(),context,'accepted-original',control.generation)
        cleanup=(await store.claim_job_cleanups('cleaner',30,limit=1))[0]
        assert cleanup['generation']==old.generation
        assert cleanup['external_execution_id']=='accepted-original'
        assert (await store.get_job(job_id)).state==JobState.PAUSED
    finally:await store.close()


def request(name: str, kind: JobKind) -> JobRequest:
    return JobRequest(local_job_id=name, kind=kind, adapter={
        JobKind.HARNESS: "child-harness",
        JobKind.PROVIDER: "image.generate",
        JobKind.OPERATION: "media-render",
    }[kind], descriptor_id=name, descriptor_version="1", descriptor_digest="a" * 64,
        idempotency_key="pause-" + name + "-request", parameters={})


async def setup(tmp_path):
    store = Store("sqlite+aiosqlite:///" + str(tmp_path / "pause.db"))
    await store.initialize()
    profile = HarnessCatalog().resolve("codex", "gpt-5.6", "standard")
    thread = await store.create_thread(ThreadCreate(harness=Harness.CODEX, model="gpt-5.6",
        reasoning_level="standard", title="Pause"), profile, "owner")
    turn, _, _ = await store.create_turn(thread.id, TurnCreate(message="run",
        idempotency_key="pause-origin-turn"), profile, "owner")
    return store, profile, thread, turn


async def test_pause_is_idempotent_and_only_harness_jobs_become_participants(tmp_path):
    store, profile, thread, turn = await setup(tmp_path)
    try:
        _, jobs = await store.create_job_group("owner", JobGroupCreate(thread_id=thread.id,
            origin_turn_id=turn.id, idempotency_key="pause-mixed-group",
            jobs=(request("agent", JobKind.HARNESS), request("provider", JobKind.PROVIDER),
                request("operation", JobKind.OPERATION))))
        first = await store.request_thread_pause(thread.id, "owner")
        second = await store.request_thread_pause(thread.id, "owner")
        assert first.operation_id == second.operation_id
        assert first.generation == second.generation == 1
        assert first.state == ThreadControlState.PAUSED
        participants = await store.list_pause_participants(thread.id, first.generation)
        assert {(value.kind, value.participant_id) for value in participants} == {
            ("primary_harness", turn.id), ("child_harness", jobs[0].id)}
        assert (await store.get_job(jobs[0].id)).state == JobState.PAUSED
        assert (await store.get_job(jobs[1].id)).state == JobState.CREATED
        assert (await store.get_job(jobs[2].id)).state == JobState.CREATED
    finally:
        await store.close()


async def test_resume_requeues_only_paused_harness_and_unfences_claims(tmp_path):
    store, profile, thread, turn = await setup(tmp_path)
    try:
        _, jobs = await store.create_job_group("owner", JobGroupCreate(thread_id=thread.id,
            origin_turn_id=turn.id, idempotency_key="pause-resume-group",
            jobs=(request("agent", JobKind.HARNESS), request("provider", JobKind.PROVIDER))))
        control = await store.request_thread_pause(thread.id, "owner")
        await store.complete_pause_participant(thread.id, control.generation,
            "primary_harness", turn.id, checkpoint_ref="sha256:" + "b" * 64,
            native_thread_id="native-primary")
        assert (await store.get_thread_control(thread.id)).state == ThreadControlState.PAUSED
        assert await store.claim_available_jobs("worker", "node", 30, limit=4) == []
        resumed = await store.resume_thread(thread.id, "owner")
        assert resumed.state == ThreadControlState.RUNNING
        assert (await store.get_job(jobs[0].id)).state == JobState.QUEUED
        assert (await store.get_job(jobs[1].id)).state == JobState.CREATED
        participants = await store.list_pause_participants(thread.id, control.generation)
        assert all(value.state == PauseParticipantState.RESUMED for value in participants)
        continued, _, _ = await store.create_turn(thread.id, TurnCreate(message="继续",
            idempotency_key="pause-resume-context"), profile, "owner")
        assert continued.message == "继续"
        assert "[pause_resume_context]" in continued.runtime_message
        assert '"previous_user_objective":"run"' in continued.runtime_message
        claimed = await store.claim_available_jobs("worker", "node", 30, limit=4)
        assert {value.job_id for value in claimed} == {jobs[0].id, jobs[1].id}
    finally:
        await store.close()


async def test_paused_thread_holds_ready_continuation_and_new_turn(tmp_path):
    store, profile, thread, turn = await setup(tmp_path)
    try:
        group, jobs = await store.create_job_group("owner", JobGroupCreate(thread_id=thread.id,
            origin_turn_id=turn.id, idempotency_key="pause-terminal-group",
            jobs=(request("operation", JobKind.OPERATION),)))
        await store.transition_job(jobs[0].id, JobState.SUCCEEDED, expected_generation=0,
            result={"ok": True})
        control = await store.request_thread_pause(thread.id, "owner")
        await store.complete_pause_participant(thread.id, control.generation,
            "primary_harness", turn.id, checkpoint_ref="sha256:" + "c" * 64)
        assert (await store.get_job_outbox(group.id)).state == "ready"
        assert await store.claim_job_outbox_batch("dispatcher") == []
        with pytest.raises(RuntimeError, match="thread_paused"):
            await store.create_turn(thread.id, TurnCreate(message="continue",
                idempotency_key="paused-new-turn"), profile, "owner")
        await store.resume_thread(thread.id, "owner")
        assert len(await store.claim_job_outbox_batch("dispatcher")) == 1
    finally:
        await store.close()


async def test_terminal_primary_during_pause_settles_participant_and_control(tmp_path):
    store,_,thread,turn=await setup(tmp_path)
    try:
        await store.set_turn_state(turn.id,TurnState.RUNNING)
        control=await store.request_thread_pause(thread.id,'owner')
        participant=await store.get_pause_participant(thread.id,'primary_harness',turn.id,
            control.generation)
        assert participant.state==PauseParticipantState.REQUESTED
        await store.set_turn_state(turn.id,TurnState.FAILED,
            error_code='infrastructure_capacity_wait',error_detail='capacity unavailable')
        await store.repair_thread_heads()
        participant=await store.get_pause_participant(thread.id,'primary_harness',turn.id,
            control.generation)
        current=await store.get_thread_control(thread.id)
        assert participant.state==PauseParticipantState.FAILED
        assert participant.detail=={'terminal_state':'FAILED'}
        assert current.state==ThreadControlState.PAUSED and current.degraded
    finally:await store.close()


class PausableAdapter(BaseJobAdapter):
    def __init__(self):
        self.submits = 0; self.pauses = 0; self.cleanups = 0

    async def preflight(self, context):
        return None

    async def submit(self, context):
        self.submits += 1
        return AdapterSubmission("execution-" + str(self.submits), {"accepted": True})

    async def status(self, context, external_execution_id):
        return AdapterStatus(False)

    async def pause(self, context, external_execution_id):
        self.pauses += 1
        return {"checkpoint_ref": "sha256:" + "d" * 64,
            "native_thread_id": "native-child", "external_execution_id": external_execution_id}

    async def cleanup(self, context, external_execution_id):
        self.cleanups += 1


async def test_running_child_harness_checkpoints_and_resubmits_from_pause_snapshot(tmp_path):
    store, _, thread, turn = await setup(tmp_path)
    adapter = PausableAdapter()
    worker = JobWorker(store, {"child-harness": adapter}, node_id="node", worker_id="worker")
    try:
        _, jobs = await store.create_job_group("owner", JobGroupCreate(thread_id=thread.id,
            origin_turn_id=turn.id, idempotency_key="pause-running-child-group",
            jobs=(request("agent", JobKind.HARNESS),)))
        assert await worker.run_once() == 1
        assert (await store.get_job(jobs[0].id)).state == JobState.WAITING_EXTERNAL
        control = await store.request_thread_pause(thread.id, "owner")
        assert (await store.get_job(jobs[0].id)).state == JobState.PAUSING
        assert await worker.run_once() == 1
        paused = await store.get_pause_participant(thread.id, "child_harness",
            jobs[0].id, control.generation)
        assert paused.state == PauseParticipantState.PAUSED
        assert paused.checkpoint_ref == "sha256:" + "d" * 64
        assert paused.native_thread_id == "native-child"
        assert (await store.get_job(jobs[0].id)).state == JobState.PAUSED
        await store.complete_pause_participant(thread.id, control.generation,
            "primary_harness", turn.id, checkpoint_ref="sha256:" + "e" * 64)
        await store.resume_thread(thread.id, "owner")
        assert await worker.run_once() == 1
        assert adapter.submits == 2 and adapter.pauses == 1 and adapter.cleanups == 1
    finally:
        await store.close()


async def test_accepted_provider_can_reconcile_while_paused_but_unsubmitted_provider_cannot(tmp_path):
    store, _, thread, turn = await setup(tmp_path)
    try:
        _, jobs = await store.create_job_group("owner", JobGroupCreate(thread_id=thread.id,
            origin_turn_id=turn.id, idempotency_key="pause-provider-group",
            jobs=(request("accepted", JobKind.PROVIDER),
                request("not-submitted", JobKind.PROVIDER))))
        attempt = await store.claim_job(jobs[0].id, "seed", "node", 30)
        await store.record_job_acceptance(jobs[0].id, "seed", attempt.generation,
            external_execution_id="provider-task", receipt={"provider_id": "provider-task"})
        await store.defer_accepted_job(jobs[0].id, "seed", attempt.generation)
        await store.request_thread_pause(thread.id, "owner")
        claimed = await store.claim_available_jobs("reconciler", "node", 30, limit=4)
        assert [value.job_id for value in claimed] == [jobs[0].id]
        assert (await store.get_job(jobs[1].id)).generation == 0
    finally:
        await store.close()


async def test_partial_pause_reports_failed_primary_and_frozen_child(tmp_path):
    store,_,thread,turn=await setup(tmp_path)
    try:
        _,jobs=await store.create_job_group("owner",JobGroupCreate(thread_id=thread.id,
            origin_turn_id=turn.id,idempotency_key="partial-pause-test",
            jobs=(request("agent",JobKind.HARNESS),)))
        active=await store.claim_turn(turn.id,"worker",30)
        await store.set_turn_state(turn.id,TurnState.RUNNING,
            lease_owner="worker",recovery_generation=active.recovery_generation)
        control=await store.request_thread_pause(thread.id,"owner")
        await store.complete_pause_participant(thread.id,control.generation,"primary_harness",
            turn.id,failed=True,turn_lease_owner="worker",turn_lease_generation=active.recovery_generation)
        final=await store.get_thread_control(thread.id,"owner")
        assert final.state==ThreadControlState.PAUSED and final.degraded
        assert final.detail["failed"]==1
        assert (await store.get_job(jobs[0].id)).state==JobState.PAUSED
    finally:
        await store.close()
