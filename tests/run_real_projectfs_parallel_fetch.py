#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime,timezone
import hashlib
import json
import math
from pathlib import Path
import subprocess
import time
import uuid

import httpx

from run_real_parallel_protocol import load_platform_settings
from run_real_project_file_parallel_turn import remove_thread
from sandbox_harness.common.storage.objects import object_store


TERMINAL={"COMPLETED","WAITING_USER","FAILED","CANCELLED","PAUSED"}


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--base-url',default='http://127.0.0.1:24767/')
    parser.add_argument('--mib',type=int,default=32)
    parser.add_argument('--report',default='.data/evidence/projectfs-parallel-fetch-real.json')
    args=parser.parse_args()
    if not 16<=args.mib<=128:raise ValueError('projectfs_parallel_fetch_shape_invalid')
    settings=load_platform_settings();objects=object_store(settings);thread_id='';reference=''
    identity=uuid.uuid4().hex;started=time.monotonic()
    size=args.mib*1024*1024;block=hashlib.sha256(identity.encode()).digest()
    data=(block*(size//len(block)+1))[:size];digest=hashlib.sha256(data).hexdigest()
    path='assets/pf09-'+identity[:12]+'.bin'
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get('api/session')
        try:
            response=await client.post('api/threads',json={'harness':'codex','model':'gpt-5.6',
                'reasoning_level':'standard','title':'ProjectFS parallel range gate'})
            response.raise_for_status();thread_id=response.json()['id']
            response=await client.post(f'api/threads/{thread_id}/project-files',
                params={'path':path,'mime':'application/octet-stream'},content=data)
            response.raise_for_status();uploaded=response.json();reference='sha256:'+digest
            if uploaded['sha256']!=digest or uploaded['size']!=size:
                raise AssertionError('projectfs_parallel_upload_identity_mismatch')
            prompt=(f'必须实际运行 sha256sum /workspace/project/{path}；结果严格等于 {digest} '
                '后只回复 PF09-OK。不要修改文件，不要生成其他输出。')
            response=await client.post(f'api/threads/{thread_id}/turns',json={'message':prompt,
                'attachments':[],'idempotency_key':'pf09-'+identity,'delivery_mode':'start'})
            response.raise_for_status();turn_id=response.json()['id'];deadline=time.monotonic()+900
            final=None
            while time.monotonic()<deadline:
                response=await client.get(f'api/turns/{turn_id}');response.raise_for_status()
                final=response.json()
                if final['state'] in TERMINAL:break
                await asyncio.sleep(.2)
            if not final or final['state']!='COMPLETED':
                raise AssertionError('projectfs_parallel_fetch_turn_failed')
            history=await client.get(f'api/turns/{turn_id}/events/history',params={'limit':1000})
            history.raise_for_status();events=[row for row in history.json()
                if (row.get('payload') or {}).get('activity_id')==
                    'project-file-fetch:'+uploaded['id']]
            kinds=[row.get('kind') for row in events]
            if not kinds or kinds[0]!='step_started' or kinds[-1]!='step_finished':
                raise AssertionError('projectfs_parallel_fetch_boundaries_missing:'+repr(kinds))
            progress=[row['payload']['detail'] for row in events
                if row.get('kind')=='step_progress']
            values=[int(row.get('bytes_current') or 0) for row in progress]
            if len(progress)<2 or values!=sorted(values) or values[-1]!=size:
                raise AssertionError('projectfs_parallel_fetch_progress_invalid:'+repr(values))
            expected_chunks=min(16,math.ceil(size/settings.runtime_projectfs_fetch_chunk_bytes))
            final_detail=events[-1]['payload']['detail']
            if (int(final_detail.get('bytes_current') or 0)!=size
                    or int(final_detail.get('chunks_total') or 0)!=expected_chunks
                    or final_detail.get('cache_hit') is not False):
                raise AssertionError('projectfs_parallel_fetch_receipt_invalid:'+repr(final_detail))
            items=await client.get(f'api/threads/{thread_id}/items');items.raise_for_status()
            item_rows=items.json();project_steps=[row for row in item_rows
                if row.get('turn_id')==turn_id and (row.get('payload') or {}).get(
                    'activity_id')=='project-file-fetch:'+uploaded['id']]
            if (len(project_steps)!=1 or project_steps[0].get('status')!='completed'
                    or (project_steps[0].get('payload') or {}).get('detail',{}).get(
                        'bytes_current')!=size):
                raise AssertionError('projectfs_parallel_fetch_item_not_closed:'+repr(project_steps))
            replies=[row.get('summary','') for row in item_rows
                if row.get('turn_id')==turn_id and row.get('type')=='agent_message']
            if not any('PF09-OK' in value for value in replies):
                raise AssertionError('projectfs_parallel_fetch_digest_verification_missing')
            report={'passed':True,'revision':subprocess.check_output(
                ['git','rev-parse','HEAD'],text=True).strip(),
                'started_at':datetime.now(timezone.utc).isoformat(),'thread_id':thread_id,
                'turn_id':turn_id,'sandbox_id':final['sandbox_id'],'path':path,'bytes':size,
                'sha256':digest,'fetch_concurrency':settings.runtime_projectfs_fetch_concurrency,
                'fetch_chunk_bytes':settings.runtime_projectfs_fetch_chunk_bytes,
                'chunks_total':expected_chunks,'progress_samples':len(progress),
                'single_completed_step':True,
                'elapsed_seconds':round(time.monotonic()-started,3),'cleanup':True}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if thread_id:await remove_thread(client,thread_id)
            if reference:await asyncio.to_thread(objects.delete,reference)


if __name__=='__main__':asyncio.run(main())
