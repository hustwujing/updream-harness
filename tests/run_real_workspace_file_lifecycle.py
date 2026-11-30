#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import io
import json
from pathlib import Path,PurePosixPath
import subprocess
import tarfile
import time
import uuid

import httpx
from sqlalchemy import select

from run_real_parallel_protocol import load_platform_settings
from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.db.models import CheckpointVersionRow,EventRow
from sandbox_harness.common.storage.objects import object_store


TERMINAL={"COMPLETED","WAITING_USER","FAILED","CANCELLED","PAUSED"}


class IteratorReader(io.RawIOBase):
    def __init__(self,iterator):self.iterator=iter(iterator);self.pending=memoryview(b'');self.done=False
    def readable(self):return True
    def readinto(self,target):
        if self.done:return 0
        view=memoryview(target);written=0
        while written<len(view):
            if not self.pending:
                try:self.pending=memoryview(next(self.iterator))
                except StopIteration:self.done=True;break
            count=min(len(view)-written,len(self.pending));view[written:written+count]=self.pending[:count]
            self.pending=self.pending[count:];written+=count
        return written


async def remove_thread(client,thread_id):
    for _ in range(240):
        response=await client.delete(f"api/threads/{thread_id}")
        if response.status_code==204:return
        if response.status_code==409:await asyncio.sleep(.5);continue
        response.raise_for_status();value=response.json()
        if value.get("state")!="pending":return
        operation=value["operation_id"]
        for _ in range(240):
            current=await client.get(f"api/lifecycle/{operation}");current.raise_for_status()
            state=current.json()["state"]
            if state=="completed":return
            if state=="refused":raise RuntimeError(current.json().get("error_code"))
            await asyncio.sleep(.5)
    raise TimeoutError("workspace_file_lifecycle_cleanup_timeout")


async def wait_turn(client,turn_id):
    deadline=time.monotonic()+900
    while time.monotonic()<deadline:
        response=await client.get(f"api/turns/{turn_id}");response.raise_for_status();value=response.json()
        if value["state"] in TERMINAL:return value
        await asyncio.sleep(.2)
    raise TimeoutError("workspace_file_lifecycle_turn_timeout")


def archive_contains(store,reference,maximum,path):
    reader=io.BufferedReader(IteratorReader(store.iter_bytes(reference,maximum=maximum,
        chunk_size=4*1024*1024)),4*1024*1024)
    with tarfile.open(fileobj=reader,mode='r|') as archive:
        return any(PurePosixPath(member.name)==PurePosixPath(path) for member in archive)


async def main():
    parser=argparse.ArgumentParser();parser.add_argument('--base-url',default='http://127.0.0.1:24767/')
    parser.add_argument('--report',default='.data/evidence/workspace-file-lifecycle-real.json')
    args=parser.parse_args();settings=load_platform_settings();objects=object_store(settings)
    databases=DatabaseSettings().for_service('platform-worker');core=CoreRepository(
        databases['core'],settings.redis_url,settings.redis_prefix,namespace=settings.namespace)
    thread_id='';references=[];identity=uuid.uuid4().hex;expected=('PF04-'+identity+'\n').encode();started=time.monotonic()
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get('api/session')
        try:
            response=await client.post('api/threads',json={'harness':'codex','model':'gpt-5.6',
                'reasoning_level':'standard','title':'Workspace file lifecycle gate'})
            response.raise_for_status();thread_id=response.json()['id']
            script=("set -euo pipefail\n"
                "command -v sandbox-file >/dev/null || { printf 'HOME=%s\\nPATH=%s\\n' \"$HOME\" \"$PATH\"; exit 127; }\n"
                "allocation_json=\"$(sandbox-file allocate --role editable --name pf04/source.txt)\"\n"
                "source_path=\"$(python -c 'import json,sys; print(json.loads(sys.argv[1])[\"path\"])' \"$allocation_json\")\"\n"
                "python -c 'from pathlib import Path; import sys; Path(sys.argv[1]).write_bytes(bytes.fromhex(sys.argv[2]))' "
                f'"$source_path" "{expected.hex()}"\n'
                "delivery_json=\"$(sandbox-file deliver --source \"$source_path\" --name pf04/final.txt --cleanup-source)\"\n"
                "python -c 'import json,sys; value=json.loads(sys.argv[1]); assert value[\"cleanup_source\"] is True' \"$delivery_json\"\n"
                "test -f \"$source_path\"")
            prompt=f'''使用 commandExecution 原样执行下面这段脚本，不要改写、拆分或省略：
```bash
{script}
```
脚本任一步失败时报告失败，不得回复成功标记；脚本整体成功后只回复 PF04-DELIVERED。'''
            response=await client.post(f'api/threads/{thread_id}/turns',json={'message':prompt,
                'attachments':[],'idempotency_key':'pf04-'+identity,'delivery_mode':'start'})
            response.raise_for_status();first=await wait_turn(client,response.json()['id'])
            if first['state']!='COMPLETED':raise AssertionError('pf04_delivery_turn_failed')
            files=await client.get(f'api/threads/{thread_id}/project-files');files.raise_for_status()
            artifact=next((row for row in files.json() if row['path']=='artifacts/pf04/final.txt'),None)
            if not artifact:
                snapshots={}
                for root in ('project','outputs'):
                    response=await client.get(f'api/threads/{thread_id}/sandbox/files',
                        params={'path':root,'depth':4})
                    snapshots[root]=([{'path':row.get('path',''),'type':row.get('type',''),
                        'size':row.get('size',0)} for row in response.json().get('items',[])]
                        if response.is_success else {'status':response.status_code})
                async with core.connections() as db:
                    events=list((await db.scalars(select(EventRow).where(
                        EventRow.turn_id==first['id'],EventRow.kind=='tool_finished').order_by(
                        EventRow.sequence))).all())
                tool_results=[]
                for event in events:
                    payload=json.loads(event.payload_json);result=payload.get('result') or {}
                    output=str(result.get('aggregatedOutput') or '')
                    tool_results.append({'name':payload.get('name',''),
                        'status':result.get('status',''),'exit_code':result.get('exitCode'),
                        'output_tail':output[-1024:]})
                failure={'passed':False,'revision':subprocess.check_output(
                    ['git','rev-parse','HEAD'],text=True).strip(),'thread_id':thread_id,
                    'turn_id':first['id'],'turn_state':first['state'],
                    'project_file_paths':[row['path'] for row in files.json()],
                    'sandbox_files':snapshots,'tool_results':tool_results,
                    'reason':'pf04_project_file_missing'}
                target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
                target.write_text(json.dumps(failure,ensure_ascii=False,indent=2)+'\n')
                print(json.dumps(failure,ensure_ascii=False,indent=2),flush=True)
                raise AssertionError('pf04_project_file_missing')
            value=await client.get(f"api/project-files/{artifact['id']}");value.raise_for_status()
            if value.content!=expected:raise AssertionError('pf04_artifact_bytes_mismatch')
            references.append('sha256:'+artifact['sha256'])
            async with core.connections() as db:
                version=await db.scalar(select(CheckpointVersionRow).where(
                    CheckpointVersionRow.thread_id==thread_id,
                    CheckpointVersionRow.source_turn_id==first['id'],
                    CheckpointVersionRow.state=='ACTIVE'))
            if not version:raise AssertionError('pf04_checkpoint_missing')
            references.append(version.object_ref)
            contains=await asyncio.to_thread(archive_contains,objects,version.object_ref,
                settings.max_checkpoint_bytes,'project/work/pf04/source.txt')
            if contains:raise AssertionError('pf04_cleaned_source_entered_checkpoint')
            response=await client.post(f'api/threads/{thread_id}/turns',json={
                'message':'不要调用工具。只回复 PF04-RESUMED。','attachments':[],
                'idempotency_key':'pf04-resume-'+identity,'delivery_mode':'start'})
            response.raise_for_status();second=await wait_turn(client,response.json()['id'])
            if second['state']!='COMPLETED' or second['sandbox_id']!=first['sandbox_id']:
                raise AssertionError('pf04_native_continuation_failed')
            report={'passed':True,'revision':subprocess.check_output(
                ['git','rev-parse','HEAD'],text=True).strip(),'thread_id':thread_id,
                'turn_ids':[first['id'],second['id']],'sandbox_id':first['sandbox_id'],
                'artifact_sha256':artifact['sha256'],'artifact_size':artifact['size'],
                'source_absent_from_checkpoint':True,'native_continuation':True,
                'elapsed_seconds':round(time.monotonic()-started,3)}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if thread_id:
                async with core.connections() as db:
                    rows=list((await db.scalars(select(CheckpointVersionRow).where(
                        CheckpointVersionRow.thread_id==thread_id))).all())
                    references.extend(row.object_ref for row in rows)
                await remove_thread(client,thread_id)
            for reference in set(references):
                try:await asyncio.to_thread(objects.delete,reference)
                except Exception:pass
            await core.close()


if __name__=='__main__':asyncio.run(main())
