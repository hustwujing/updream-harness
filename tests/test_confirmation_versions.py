"""Reproduce edits between preflight and the authoritative confirmation transaction."""
import os
from datetime import timedelta
from types import SimpleNamespace

import pytest

from test_job_coordinator import catalog, job
from test_support.legacy_store import Store
from sandbox_harness.common.catalog.catalog import HarnessCatalog
from sandbox_harness.common.contracts.domain import Harness, ThreadCreate, TurnCreate, MediaDraftCreate, now, identifier
from sandbox_harness.common.contracts.job_contracts import JobGroupCreate
from sandbox_harness.common.db.models import media_batch_version, media_draft_version
from sandbox_harness.common.jobs.job_coordinator import JobCoordinator, JobGroupDraftUpdate


async def test_group_changed_during_preflight_does_not_commit(tmp_path, monkeypatch):
    store = Store(os.getenv('PARALLEL_TEST_POSTGRES_URL') or 'sqlite+aiosqlite:///'+str(tmp_path/'group.db'))
    await store.initialize()
    try:
        coordinator = JobCoordinator(store, catalog())
        tid = identifier()
        group = JobGroupCreate(thread_id=tid, origin_turn_id=identifier(),
            idempotency_key=identifier(), jobs=[job('paid','image.generate')])
        draft = (await coordinator.prepare_group('owner',group)).draft
        original = store.confirm_job_group_draft

        async def edit_before_lock(*args,**kwargs):
            replacement = group.jobs[0].model_copy(update={'parameters':{'prompt':'edited'}})
            await coordinator.edit_group(draft.id,'owner',JobGroupDraftUpdate(
                expected_digest=draft.request_digest,jobs=[replacement]))
            return await original(*args,**kwargs)

        monkeypatch.setattr(store,'confirm_job_group_draft',edit_before_lock)
        with pytest.raises(RuntimeError, match='draft_digest_conflict'):
            await coordinator.confirm_group(draft.id,'owner',expected_digest=draft.request_digest)
        assert await store.list_jobs_for_thread(tid) == []
    finally:
        await store.close()


async def test_changed_media_member_invalidates_single_and_whole_batch(tmp_path):
    store = Store(os.getenv('PARALLEL_TEST_POSTGRES_URL') or 'sqlite+aiosqlite:///'+str(tmp_path/'media.db'))
    await store.initialize()
    try:
        profile = HarnessCatalog().resolve('codex','gpt-5.6','standard')
        owner = identifier()
        thread = await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model,
            reasoning_level='standard',title='Version'),profile,owner)
        turn,_,_ = await store.create_turn(thread.id,TurnCreate(message='prepare',
            idempotency_key=identifier()),profile,owner)
        spec = SimpleNamespace(kind='image',model='seedream-5.0',provider='ark',adapter='ark_image',
                               execution='sync',cancellation='unsupported')
        drafts = []
        for _ in range(2):
            row,_ = await store.create_media_draft(owner,thread.id,MediaDraftCreate(
                kind='image', model=spec.model,turn_id=turn.id,idempotency_key=identifier()),
                expires_at=now()+timedelta(minutes=5),provider_spec=spec)
            drafts.append(row)
        await store.seal_media_batch(turn.id,thread.id,owner)
        version = media_batch_version(turn.id,drafts)
        assert version == media_batch_version(turn.id,list(reversed(drafts)))
        await store.update_media_draft(row.id,owner,model=None,generation_mode=None,
            parameters={'prompt':'edited'},reference_snapshots=None)
        with pytest.raises(RuntimeError,match='draft_digest_conflict'):
            await store.confirm_media_draft(row.id,owner,provider_spec=spec,
                expected_digest=media_draft_version(row))
        with pytest.raises(RuntimeError,match='draft_digest_conflict'):
            await store.confirm_media_batch(turn.id,owner,provider_specs={v.id:spec for v in drafts},
                expected_digest=version)
        assert await store.list_media_jobs(thread.id,owner) == []
    finally:
        await store.close()
