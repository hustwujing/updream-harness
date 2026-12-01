#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid

import httpx
from sqlalchemy import select

from run_real_parallel_protocol import load_platform_settings
from run_real_workspace_file_lifecycle import remove_thread,wait_turn
from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.db.models import EventRow,TurnInputRow


async def wait_for_command(client,core,turn_id):
    deadline=time.monotonic()+300
    while time.monotonic()<deadline:
        turn=await client.get(f'api/turns/{turn_id}');turn.raise_for_status()
        if turn.json()['state'] in {'FAILED','CANCELLED'}:
            raise AssertionError('pf05_first_execution_failed')
        async with core.connections() as db:
            started=await db.scalar(select(EventRow.sequence).where(
                EventRow.turn_id==turn_id,EventRow.kind=='tool_started').limit(1))
        if started:
            await asyncio.sleep(2)
            return
        await asyncio.sleep(.1)
    raise TimeoutError('pf05_command_not_observed_before_followup')


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--base-url',default='http://127.0.0.1:24767/')
    parser.add_argument('--report',default='.data/evidence/same-turn-output-handoff-real.json')
    args=parser.parse_args();settings=load_platform_settings()
    databases=DatabaseSettings().for_service('platform-worker')
    core=CoreRepository(databases['core'],settings.redis_url,settings.redis_prefix,
        namespace=settings.namespace)
    identity=uuid.uuid4().hex;relative='pf05/final.html'
    expected=(f'<!doctype html><title>PF05-{identity}</title><main>preserved</main>\n').encode()
    digest=hashlib.sha256(expected).hexdigest();thread_id='';cleaned=False
    started=time.monotonic()
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get('api/session')
        try:
            response=await client.post('api/threads',json={'harness':'codex','model':'gpt-5.6',
                'reasoning_level':'standard','title':'Same-Turn output handoff gate'})
            response.raise_for_status();thread_id=response.json()['id']
            first_script=("set -euo pipefail\n"
                f"output_json=\"$(sandbox-file allocate --role delivery --name {relative})\"\n"
                "output_path=\"$(python -c 'import json,sys; print(json.loads(sys.argv[1])[\"path\"])' \"$output_json\")\"\n"
                "python -c 'from pathlib import Path; import sys; Path(sys.argv[1]).write_bytes(bytes.fromhex(sys.argv[2]))' "
                f'"$output_path" "{expected.hex()}"\n'
                f"python -c 'from pathlib import Path; import hashlib,sys; assert hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest()==sys.argv[2]' \"$output_path\" \"{digest}\"\n"
                "sleep 12")
            prompt=f'''使用 commandExecution 原样执行下面脚本，不要创建任何 project/work 备份：
```bash
{first_script}
```
脚本成功后只回复 PF05-FIRST。'''
            response=await client.post(f'api/threads/{thread_id}/turns',json={
                'message':prompt,'attachments':[],'idempotency_key':'pf05-'+identity,
                'delivery_mode':'start'})
            response.raise_for_status();turn=response.json();turn_id=turn['id']
            await wait_for_command(client,core,turn_id)
            followup_script=("set -euo pipefail\n"
                f"test -f /workspace/outputs/{relative}\n"
                f"python -c 'from pathlib import Path; import hashlib; assert hashlib.sha256(Path(\"/workspace/outputs/{relative}\").read_bytes()).hexdigest()==\"{digest}\"'")
            response=await client.post(f'api/turns/{turn_id}/inputs',json={
                'message':f'''不要重建、复制或改写文件。使用 commandExecution 原样执行：
```bash
{followup_script}
```
验证成功后只回复 PF05-SECOND。''','attachments':[],
                'idempotency_key':'pf05-followup-'+identity})
            response.raise_for_status();input_id=response.json()['id']
            final=await wait_turn(client,turn_id)
            if final['state']!='COMPLETED':raise AssertionError('pf05_turn_failed')
            files=await client.get(f'api/threads/{thread_id}/project-files');files.raise_for_status()
            artifact=next((row for row in files.json()
                if row['path']=='artifacts/'+relative),None)
            if not artifact:raise AssertionError('pf05_preserved_output_not_published')
            content=await client.get(f"api/project-files/{artifact['id']}");content.raise_for_status()
            if content.content!=expected:raise AssertionError('pf05_output_bytes_changed')
            async with core.connections() as db:
                appended=await db.get(TurnInputRow,input_id)
            if (not appended or appended.status!='applied'
                    or appended.delivery_mode!='deferred_safe_point'):
                raise AssertionError('pf05_followup_not_applied_at_safe_point')
            if final.get('runtime_execution_id')!=turn_id+':'+input_id:
                raise AssertionError('pf05_followup_execution_identity_missing')
            await remove_thread(client,thread_id);cleaned=True
            report={'passed':True,'revision':subprocess.check_output(
                ['git','rev-parse','HEAD'],text=True).strip(),'thread_id':thread_id,
                'turn_id':turn_id,'input_id':input_id,'sandbox_id':final['sandbox_id'],
                'artifact_sha256':artifact['sha256'],'artifact_size':artifact['size'],
                'same_turn_output_preserved':True,'followup_applied_at_safe_point':True,
                'workspace_backup_required':False,'cleanup':True,
                'elapsed_seconds':round(time.monotonic()-started,3)}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if thread_id and not cleaned:
                try:await remove_thread(client,thread_id)
                except Exception:pass
            await core.close()


if __name__=='__main__':asyncio.run(main())
