#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import time
import uuid

import httpx

from run_real_temporary_checkpoint_policy import remove_thread,wait_turn


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--base-url',default='http://127.0.0.1:24767/')
    parser.add_argument('--report',default='.data/evidence/preview-replacement-real.json')
    args=parser.parse_args();thread_id='';started=time.monotonic();report=None
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get('api/session')
        try:
            response=await client.post('api/threads',json={'harness':'codex','model':'gpt-5.6',
                'reasoning_level':'standard','title':'Preview replacement convergence gate'})
            response.raise_for_status();thread_id=response.json()['id']
            prompt=("Run this preview recovery protocol exactly. First run "
                "`sandbox-background start --name legacy-preview --timeout 3600 -- python -m "
                "http.server 8767 --bind 0.0.0.0`. It must return "
                "background_service_misclassified and a replacement_target_id. Then run "
                "`sandbox-preview start --name corrected-preview --port 8767 --replaces "
                "REPLACEMENT_TARGET_ID --timeout 3600 -- python -m http.server 8767 --bind "
                "0.0.0.0` with that exact ID. Never print a localhost, 0.0.0.0 or provider URL. "
                "Ask `sandbox-interact question --prompt 'Preview ready for inspection' "
                "--question inspected='Was preview checked?' --option yes`. After the answer, "
                "run `sandbox-preview stop JOB_ID`, verify status stopped, and reply briefly.")
            response=await client.post(f'api/threads/{thread_id}/turns',json={'message':prompt,
                'attachments':[],'idempotency_key':'preview-replacement-'+uuid.uuid4().hex,
                'delivery_mode':'start'})
            response.raise_for_status();turn_id=response.json()['id']
            interaction=None;job=None;deadline=time.monotonic()+300
            while time.monotonic()<deadline:
                jobs=await client.get(f'api/turns/{turn_id}/background-jobs');jobs.raise_for_status()
                job=next((row for row in jobs.json() if row.get('name')=='corrected-preview'
                    and row.get('status')=='running' and row.get('lifecycle')=='service'
                    and row.get('preview_port')==8767),None)
                interactions=await client.get(f'api/threads/{thread_id}/interactions')
                interactions.raise_for_status();interaction=next((row for row in interactions.json()
                    if row.get('status')=='pending'),None)
                if job and interaction:break
                current=await client.get(f'api/turns/{turn_id}');current.raise_for_status()
                if current.json()['state'] in {'COMPLETED','FAILED','CANCELLED','WAITING_USER'}:
                    raise AssertionError('replacement_turn_ended_early')
                await asyncio.sleep(.25)
            if not job or not interaction:raise TimeoutError('corrected_preview_not_ready')
            grant=await client.post(
                f'api/threads/{thread_id}/sandbox/ports/8767/grant?require_html=true')
            grant.raise_for_status();grant_value=grant.json()
            preview=await client.get(grant_value['preview_url']);preview.raise_for_status()
            if 'text/html' not in preview.headers.get('content-type',''):
                raise AssertionError('corrected_preview_not_html')
            await client.delete(f"api/sandbox-preview/{grant_value['id']}")
            answer=await client.post(f"api/interactions/{interaction['id']}/respond",json={
                'idempotency_key':'replacement-inspected-'+uuid.uuid4().hex,
                'action':'answer','answers':{'inspected':'yes'}})
            answer.raise_for_status();turn=await wait_turn(client,turn_id)
            if turn['state']!='COMPLETED':
                raise AssertionError('replacement_turn_failed:'+str(turn.get('error_code')))
            items=await client.get(f'api/threads/{thread_id}/items');items.raise_for_status()
            public='\n'.join(str(row.get('summary') or '') for row in items.json()
                if row.get('type')=='agent_message')
            if 'http://127.0.0.1' in public or 'http://0.0.0.0' in public:
                raise AssertionError('internal_preview_url_exposed')
            warning=any(row.get('payload',{}).get('code')=='background_service_misclassified'
                for row in items.json())
            stopped=any(row.get('payload',{}).get('background_job_id')==job['id']
                and row.get('payload',{}).get('status')=='stopped' for row in items.json())
            if not warning or not stopped:raise AssertionError('replacement_receipts_missing')
            report={'passed':True,'revision':subprocess.check_output(
                ['git','rev-parse','HEAD'],text=True).strip(),'thread_id':thread_id,
                'turn_id':turn_id,'terminal':turn['state'],'replacement_job_id':job['id'],
                'preview_http_status':preview.status_code,'preview_content_type':'text/html',
                'background_status':'stopped','internal_url_exposed':False,
                'elapsed_seconds':round(time.monotonic()-started,3)}
        finally:
            if thread_id:await remove_thread(client,thread_id)
    if report:
        report['cleanup']=True;target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__':asyncio.run(main())
