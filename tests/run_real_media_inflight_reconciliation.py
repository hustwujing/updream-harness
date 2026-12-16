"""MC03: disposable Media PG authority, real HappyWan, and Worker replacement."""
from __future__ import annotations

import argparse
import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import re
import time
import uuid

import asyncpg
from dotenv import dotenv_values
from sqlalchemy import select,update
from sqlalchemy.engine import make_url

from sandbox_harness.common.catalog.media_catalog import MediaCatalog
from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.contracts.domain import now
from sandbox_harness.common.db.media_repository import MediaRepository
from sandbox_harness.common.db.models import MediaJobRow
from sandbox_harness.common.storage.objects import ObjectStore
from sandbox_harness.services.media_worker.media_worker import MediaWorker

ROOT=Path(__file__).resolve().parents[1]


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--base-url',default='http://127.0.0.1:24767/')
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--timeout',type=float,default=900)
    parser.add_argument('--env-file',type=Path,default=ROOT/'.data/config/platform.env')
    parser.add_argument('--admin-env-file',type=Path,default=ROOT/'.data/config/database-admin.env')
    args=parser.parse_args()
    values=dotenv_values(args.env_file)
    admin=make_url(dotenv_values(args.admin_env_file)['SANDBOX_HARNESS_ADMIN_DATABASE_URL'])
    application=make_url(values['SANDBOX_HARNESS_MEDIA_DATABASE_URL'])
    assert admin.host==application.host and admin.port==application.port
    assert admin.host in {'127.0.0.1','localhost'}
    assert re.fullmatch(r'[a-z_][a-z0-9_]*',application.username)
    database='test_mc03_'+uuid.uuid4().hex[:16]
    admin_url=admin.set(database=database).render_as_string(hide_password=False)
    app_url=application.set(database=database).render_as_string(hide_password=False)
    conn=await asyncpg.connect(admin.render_as_string(hide_password=False).replace('postgresql+asyncpg:','postgresql:'))
    await conn.execute(f'CREATE DATABASE "{database}"')
    migration=MediaRepository(admin_url)
    try:await migration.initialize()
    finally:await migration.close()
    setup=await asyncpg.connect(admin_url.replace('postgresql+asyncpg:','postgresql:'))
    try:
        role='"'+application.username+'"'
        await setup.execute(f'GRANT CONNECT ON DATABASE "{database}" TO {role}')
        await setup.execute(f'GRANT USAGE ON SCHEMA public TO {role}')
        await setup.execute(f'GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA public TO {role}')
    finally:await setup.close()
    state=args.report.resolve().parent/('mc03-state-'+database)
    state.mkdir(parents=True,exist_ok=True,mode=0o700)
    settings=Settings(backend='fake',data_root=state,object_backend='local',media_worker_concurrency=2,
        media_job_lease_seconds=10,media_provider_global_inflight_limit=1,
        media_reconciliation_interval_seconds=2,video_task_timeout_seconds=600,
        dashscope_video_create_url=values['SANDBOX_HARNESS_DASHSCOPE_VIDEO_CREATE_URL'],
        dashscope_video_task_url=values['SANDBOX_HARNESS_DASHSCOPE_VIDEO_TASK_URL'])
    os.environ['SANDBOX_HARNESS_UPSTREAM_VIDEO_KEY']=values['SANDBOX_HARNESS_UPSTREAM_VIDEO_KEY']
    store=MediaRepository(app_url,provider_inflight_limit=1)
    identities=[uuid.uuid4().hex for _ in range(2)]
    for index,identity in enumerate(identities):
        await store.accept_source_job({'dispatch_id':uuid.uuid4().hex,'media_job_id':identity,
            'source_job_id':uuid.uuid4().hex,'source_generation':1,'request_digest':uuid.uuid4().hex*2,
            'owner_id':'mc03-owner','thread_id':'mc03-thread','kind':'video','model':'happywan',
            'generation_mode':'text_to_video','provider':'alibaba','adapter':'happywan_video',
            'execution_mode':'async','cancellation_mode':'unsupported','references':[],
            'parameters':{'prompt':f'A simple blue sphere rotates slowly on a white background, variation {index}',
                'duration':2,'resolution':'480p','aspect_ratio':'16:9','generate_audio':False},
            'output_contracts':[{'artifact_role':'generated_videos','mime_patterns':['video/*'],
                'max_item_bytes':64*1024*1024}]})
    objects=ObjectStore(state/'objects');worker=MediaWorker(settings,store,objects,MediaCatalog())
    runner=asyncio.create_task(worker.run());started=time.monotonic()
    accepted={};queued=False;unknown=False;shifted=False;restarted=False;complete=False
    try:
        while time.monotonic()-started<args.timeout:
            async with store.connections() as db:
                rows=list((await db.scalars(select(MediaJobRow).where(MediaJobRow.id.in_(identities))
                    .order_by(MediaJobRow.created_at))).all())
            for row in rows:
                if row.provider_job_id:
                    if row.id in accepted and accepted[row.id]!=row.provider_job_id:
                        raise AssertionError('provider_identity_changed')
                    accepted[row.id]=row.provider_job_id
            if any(row.phase=='provider_capacity_wait' for row in rows):queued=True
            if any(row.status=='unknown' for row in rows):unknown=True
            # Test-only clock fault, after authoritative Provider acceptance.
            if accepted and queued and not shifted:
                first=next(row for row in rows if row.provider_job_id)
                async with store.transaction() as db:
                    await db.execute(update(MediaJobRow).where(MediaJobRow.id==first.id,
                        MediaJobRow.provider_job_id==first.provider_job_id).values(
                            provider_started_at=now()-timedelta(seconds=7201)))
                shifted=True
            if unknown and len(accepted)==2 and not restarted:
                old_owner=worker.owner;worker.stop_event.set();await runner
                async with store.transaction() as db:
                    await db.execute(update(MediaJobRow).where(MediaJobRow.lease_owner==old_owner).values(
                        lease_expires_at=now()-timedelta(seconds=1),
                        updated_at=now()-timedelta(seconds=3)))
                worker=MediaWorker(settings,store,objects,MediaCatalog())
                runner=asyncio.create_task(worker.run());restarted=True
            if any(row.status=='failed' for row in rows):
                raise RuntimeError('real_provider_failed:'+','.join(row.error_code for row in rows if row.status=='failed'))
            if all(row.status=='succeeded' for row in rows):
                assert queued and unknown and restarted and len(accepted)==2
                assert all(row.output_size>0 and row.output_mime.startswith('video/') for row in rows)
                complete=True;break
            await asyncio.sleep(1)
        if not complete:raise TimeoutError('mc03_reconciliation_timeout')
    finally:
        worker.stop_event.set();await runner
        await store.close()
        report={'case':'MC03','passed':complete,'real_provider':'happywan','real_postgresql':True,
            'authorization':'isolated source-permit fixture','test_global_limit':1,
            'production_default_limit':30,'queue_observed':queued,'unknown_observed':unknown,
            'replacement_worker_observed':restarted,'provider_identities':accepted,
            'generation_submissions':len(accepted),'duration_seconds':round(time.monotonic()-started,2),
            'test_database':database,'database_removed':complete}
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(report,indent=2)+'\n')
        if complete:await conn.execute(f'DROP DATABASE "{database}" WITH (FORCE)')
        await conn.close();print(json.dumps(report),flush=True)


if __name__=='__main__':asyncio.run(main())
