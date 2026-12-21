"""Offline fault audit. Run with PYTHONPATH=src:tests. No network or production database."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

import httpx

from sandbox_harness.common.catalog.media_catalog import MediaCatalog
from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.contracts.domain import now
from sandbox_harness.common.contracts.job_errors import JOB_ERROR_CONTRACTS
from sandbox_harness.common.contracts.public_errors import (
    external_error_detail, public_error_reason, public_job_result,
)
from sandbox_harness.common.db.media_repository import MediaRepository
from sandbox_harness.common.db.models import MediaJobRow, MediaDraftRow, MediaBatchRow
from sandbox_harness.common.storage.objects import ObjectStore
from sandbox_harness.services.media_worker.media_worker import MediaWorker
from test_media_repository import source_payload

CATALOG = '[{"kind":"video","model":"pixverse-v7","enabled":true}]'


async def continuation(repo):
    await repo.accept_source_job(source_payload())
    async with repo.transaction() as db:
        job = await db.get(MediaJobRow, 'media-job')
        job.source_job_id = None
        job.turn_id = 'turn'
        job.status = 'failed'
        job.error_code = 'provider_input_invalid'
        job.provider_job_id = 'accepted'
        job.error_detail = external_error_detail('InvalidParameter', 'Unsupported size')
        draft = await db.get(MediaDraftRow, job.draft_id)
        draft.turn_id = 'turn'
        db.add(MediaBatchRow(turn_id='turn', thread_id='thread', owner_id='owner',
            status='sealed', origin_finished=True, created_at=now(), updated_at=now()))
    view = await repo.get_media_job('media-job', 'owner')
    ready, group = await repo.media_continuation_group('turn')
    assert ready and len(group) == 1 and view.error_reason and view.error_guidance
    return {field: getattr(view, field) == group[0].get(field) for field in
            ('error_code','error_reason','error_guidance','side_effect_state','troubleshooting_id')}


async def submission(repo, root, status, body):
    await repo.accept_source_job(dict(source_payload(), model='pixverse-v7', provider='pixverse',
        kind='video', generation_mode='text_to_video', adapter='pixverse_v7_video',
        cancellation_mode='unsupported'))
    worker = MediaWorker(Settings(backend='fake', data_root=root, _env_file=None),
        repo, ObjectStore(root/'objects'), MediaCatalog(CATALOG))
    provider = worker.external_providers['pixverse_v7_video']
    calls = []

    def mock(request):
        calls.append(request.method)
        return httpx.Response(status, json=body)

    provider._client = AsyncMock(side_effect=lambda: httpx.AsyncClient(
        base_url=provider.base_url, transport=httpx.MockTransport(mock)))
    outcomes = []
    for _ in range(2):
        jobs = await repo.claim_media_jobs(worker.owner)
        if not jobs:
            break
        await worker.process(jobs[0])
        async with repo.transaction() as db:
            row = await db.get(MediaJobRow, 'media-job')
            outcomes.append((row.status, row.phase, row.error_code))
            # Advance eligibility only. Do not clear any submission identity.
            row.lease_expires_at = None
    return dict(calls=calls, outcomes=outcomes)


async def isolated(callback, *args):
    with TemporaryDirectory(dir='.data/tmp') as directory:
        root = Path(directory).resolve()
        repo = MediaRepository('sqlite+aiosqlite:///' + str(root/'audit.db'))
        try:
            await repo.initialize()
            return await callback(repo, root, *args) if args else await callback(repo)
        finally:
            await repo.close()


async def main():
    result = {'continuation_matches_api': await isolated(continuation)}
    for status, body in [(503, {'ErrCode':500100}), (503, {}), (200, {}),
                         (200, {'ErrCode':500090}), (200, {'ErrCode':400017}), (429, {})]:
        result[f"submit_{status}_{body.get('ErrCode','missing')}"] = await isolated(submission, status, body)
    from sandbox_harness.services.media_worker.pixverse_video import PixVerseV7Provider
    provider = PixVerseV7Provider(SimpleNamespace(), MediaCatalog(CATALOG), None, None, None)
    for identity, state in [(999, 1), (123, True), (123, 5), (123, 7)]:
        response = {'ErrCode':0, 'Resp':{'id':identity, 'status':state,
                    'url':'https://media.pixverseai.cn/fixture.mp4'}}
        provider._client = AsyncMock(side_effect=lambda: httpx.AsyncClient(base_url=provider.base_url,
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=response))))
        receipt = await provider.poll({'provider_job_id':'123'})
        result[f'poll_{identity}_{state}'] = (receipt.status, receipt.error_code)
    marker = 'synthetic_fixture'
    result['marker_visible'] = {name: marker in public_error_reason(external_error_detail('invalid', prefix+marker))
        for name,prefix in [('bearer','Bearer '),('token','token='),('path','/workspace/tmp/'),
                            ('key','api_key='),('url','https://invalid.example/'),('prompt','prompt=')]}
    for code in JOB_ERROR_CONTRACTS:
        value = public_job_result({'error_code':code,'error_detail':'private'}, identity='id',origin='job-worker')
        assert value['error_message'] and value['error_guidance'] and 'private' not in str(value)
    result['registered_job_codes'] = len(JOB_ERROR_CONTRACTS)
    result['same_reference'] = public_job_result({'error_code':'provider_input_invalid'},identity='id',
        origin='job-worker')['troubleshooting_id'] == public_job_result({'error_code':'provider_input_invalid'},
        identity='id',origin='job')['troubleshooting_id']
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    with patch.dict('os.environ', {'SANDBOX_HARNESS_PIXVERSE_API_KEY':'fixture'}, clear=True):
        asyncio.run(main())
