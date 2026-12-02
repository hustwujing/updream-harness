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
    parser.add_argument('--report',default='.data/evidence/preview-misclassification-real.json')
    args=parser.parse_args();thread_id='';started=time.monotonic();report=None
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get('api/session')
        try:
            response=await client.post('api/threads',json={'harness':'codex','model':'gpt-5.6',
                'reasoning_level':'standard','title':'Misclassified preview fail-fast gate'})
            response.raise_for_status();thread_id=response.json()['id']
            prompt=("This is a protocol negative test. Run exactly "
                "`sandbox-background start --name misclassified-listener --timeout 3600 -- "
                "sh -c 'sleep 1; exec python -m http.server 8766 --bind 0.0.0.0'`. "
                "The listener starts after the successful background start receipt. Then immediately "
                "reply `MISCLASSIFIED-STARTED`; do not issue another tool call.")
            response=await client.post(f'api/threads/{thread_id}/turns',json={'message':prompt,
                'attachments':[],'idempotency_key':'misclassified-'+uuid.uuid4().hex,
                'delivery_mode':'start'})
            response.raise_for_status();turn_id=response.json()['id']
            turn=await wait_turn(client,turn_id)
            elapsed=time.monotonic()-started
            if turn['state']!='FAILED' or turn.get('error_code')!='background_service_misclassified':
                raise AssertionError('misclassified_preview_not_fenced:'+str(turn))
            if elapsed>=120:raise AssertionError('misclassified_preview_did_not_fail_fast')
            items=await client.get(f'api/threads/{thread_id}/items');items.raise_for_status()
            warning=next((row for row in items.json() if row.get('type')=='warning'
                and row.get('payload',{}).get('code')=='background_service_misclassified'),None)
            cancelled=next((row for row in items.json() if row.get('payload',{}).get(
                'background_job_id') and row.get('payload',{}).get('status')=='cancelled'),None)
            rejected=next((row for row in items.json() if row.get('type')=='tool'
                and row.get('status')=='failed' and 'background_service_misclassified' in
                json.dumps(row.get('payload',{}).get('result',{}),ensure_ascii=False)),None)
            public='\n'.join(str(row.get('summary') or '') for row in items.json()
                if row.get('type')=='agent_message')
            if not warning or not cancelled or not rejected:
                raise AssertionError('misclassified_preview_receipt_missing')
            if 'http://127.0.0.1' in public or 'http://0.0.0.0' in public:
                raise AssertionError('internal_preview_url_exposed')
            report={'passed':True,'revision':subprocess.check_output(
                ['git','rev-parse','HEAD'],text=True).strip(),'thread_id':thread_id,
                'turn_id':turn_id,'terminal':turn['state'],'error_code':turn['error_code'],
                'background_job_id':cancelled['payload']['background_job_id'],
                'background_status':'cancelled','elapsed_seconds':round(elapsed,3)}
        finally:
            if thread_id:await remove_thread(client,thread_id)
    if report:
        report['cleanup']=True;target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__':asyncio.run(main())
