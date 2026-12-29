"""Read-only Vela service probes and recovery signals, aggregate output only."""
import asyncio
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from collections import defaultdict
import subprocess

import asyncpg
from dotenv import dotenv_values
import httpx

PREFIX='sandbox-harness-parallel-ali-'
UNITS=('api-0','api-1','task-client-0','task-client-1','platform-worker','platform-worker-1',
       'job-worker','allocation-worker','sandbox-gateway-aliyun','media-worker','site-worker',
       'controlled-worker','gpu-scheduler','image-inference','task-projector')
DUAL=('task-projector','platform-worker','job-worker','allocation-worker','sandbox-gateway-aliyun',
      'media-worker','site-worker','controlled-worker','gpu-scheduler','image-inference')
UNITS=tuple(dict.fromkeys((*UNITS,*(name+'-1' for name in DUAL))))
HTTP={'api-0':'127.0.0.1:24767/api/health','api-1':'127.0.0.1:24769/api/health',
      'task-client-0':'127.0.0.1:24768/health','task-client-1':'127.0.0.1:24770/health',
      'sandbox-gateway-aliyun':'10.194.49.8:29882/health','gpu-scheduler':'127.0.0.1:8913/health'}
SQL="""
SELECT
 NOT EXISTS(SELECT 1 FROM platform_leaders WHERE id='platform-coordinator' AND owner<>'' AND expires_at>now()) AS missing_leader,
 NOT EXISTS(SELECT 1 FROM nodes WHERE id=$1 AND status='ready' AND heartbeat_at>now()-interval '60 seconds') AS stale_job_node,
 (SELECT count(*) FROM turns WHERE lease_owner<>'' AND lease_expires_at<now()-interval '30 seconds'
 AND state NOT IN ('COMPLETED','FAILED','CANCELLED','WAITING_USER','PAUSED')) AS overdue_turns,
 (SELECT count(*) FROM job_leases WHERE expires_at<now()-interval '30 seconds') AS overdue_jobs,
 (SELECT count(*) FROM sandbox_allocations WHERE state='SENDING'
 AND claim_expires_at<now()-interval '30 seconds') AS overdue_allocations,
 (SELECT count(*) FROM task_projection_dirty WHERE due_at<now()-interval '60 seconds'
 AND (claim_expires_at IS NULL OR claim_expires_at<now())) AS overdue_projections,
 (SELECT count(*) FROM turns WHERE recovery_generation>1 AND updated_at>now()-interval '24 hours') AS reclaimed_turns_24h,
 (SELECT count(*) FROM turns WHERE recovery_generation>1 AND state='FAILED'
 AND updated_at>now()-interval '24 hours') AS failed_reclaimed_turns_24h
"""


def units():
    result=subprocess.run(['systemctl','show','--property=Id,ActiveState,SubState,MainPID',
        *(PREFIX+name+'.service' for name in UNITS)],capture_output=True,text=True,timeout=5)
    ready=set()
    for block in result.stdout.split('\n\n'):
        values=dict(line.split('=',1) for line in block.splitlines() if '=' in line)
        if values.get('SubState')=='running' and values.get('ActiveState')=='active' and int(values.get('MainPID',0))>1:
            ready.add(values['Id'].removeprefix(PREFIX).removesuffix('.service'))
    return {name:name in ready for name in UNITS}


async def probe(client,name,url):
    try:
        async with asyncio.timeout(4):
            response=await client.get('http://'+url)
            payload=response.raise_for_status().json()
            if name.startswith('api-') or name.startswith('task-client-'):
                if payload['instance']['index']!=int(name[-1]):return False
            return payload.get('status')=='ok' and payload.get('ready',True) is True
    except (httpx.HTTPError,TimeoutError,ValueError,KeyError,TypeError):
        return False


async def listener(port):
    try:
        _,writer=await asyncio.wait_for(asyncio.open_connection('127.0.0.1',port),2)
        writer.close()
        return True
    except (TimeoutError,OSError):
        return False


def recoveries(root,since):
    groups=defaultdict(dict)
    # Only parse takeover events. Do not emit identifiers, model input or output.
    # Root-owned controlled-operation logs remain private. Their outstanding
    # leases are covered by the all-Job work query.
    for prefix in ('platform-worker','job-worker'):
        for path in root.glob(prefix+'-*.telemetry.jsonl'):
            try:
                if path.is_symlink() or path.stat().st_mtime<since.timestamp():continue
                source=path.open('rb')
            except FileNotFoundError:
                continue
            with source as handle:
                for line in handle:
                    if b'.recovery.claimed' not in line:continue
                    try:
                        r=json.loads(line)
                        if r['signal']!='log' or datetime.fromisoformat(r['timestamp'])<since:continue
                        name=r['event_name']
                        if name not in ('turn.recovery.claimed','job.recovery.claimed'):continue
                        kind=name.split('.')[0]
                        a=r['attributes']
                        key=a['updream.'+kind+'_id']
                        groups[kind][key]=max(groups[kind].get(key,0),float(a['updream.duration_ms']))
                    except (KeyError,ValueError,TypeError):continue
    return {kind:dict(affected=len(data),max_claim_delay_ms=max(data.values(),default=None))
            for kind,data in groups.items()}


async def check():
    cfg=dotenv_values('.data/config/platform.env',interpolate=False)
    services=await asyncio.to_thread(units)
    async with httpx.AsyncClient(trust_env=False,timeout=3) as client:
        checks=await asyncio.gather(*(probe(client,k,v) for k,v in HTTP.items()))
    endpoints=dict(zip(HTTP,checks))
    endpoints['image-inference-listener']=await listener(8912)
    alerts=['unit.'+k for k,v in services.items() if not v]+['probe.'+k for k,v in endpoints.items() if not v]
    state={}
    try:
        url=cfg['SANDBOX_HARNESS_CORE_DATABASE_URL'].replace('+asyncpg','')
        db=await asyncpg.connect(url,timeout=3,server_settings={'default_transaction_read_only':'on',
            'statement_timeout':'4000','application_name':'vela_application_health'})
        try:
            state=dict(await db.fetchrow(SQL,cfg.get('SANDBOX_HARNESS_JOB_NODE_ID','local-sandbox')))
        finally:await db.close()
        alerts.extend(k for k,v in state.items() if v and not k.endswith('_24h'))
    except Exception:
        alerts.append('work_state_unavailable')
    since=datetime.now(timezone.utc)-timedelta(minutes=10)
    return dict(status='degraded' if alerts else 'ok',services=services,probes=endpoints,alerts=alerts,
                work=state,recovery_10m=recoveries(Path('.data/logs'),since))


if __name__=='__main__':
    try:
        print(json.dumps(asyncio.run(check()),sort_keys=True,allow_nan=False))
    except Exception:
        print(json.dumps({'status':'unknown','alerts':['application_health_unavailable']}))
        raise SystemExit(1)
