#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

import httpx
from dotenv import dotenv_values


ROOT=Path(__file__).resolve().parents[1]
CASES=('GPU01','GPU02','GPU03','GPU04','GPU05','GPU06')


def environment():
    values=dotenv_values(ROOT/'.data/config/platform.env')
    return str(values['SANDBOX_HARNESS_GPU_SCHEDULER_URL']).rstrip('/'),str(
        values['SANDBOX_HARNESS_GPU_SCHEDULER_TOKEN'])


def request(run_id,case,index,model='sam3',owner='gpu-real-gate'):
    identity=f'{run_id}-{case.lower()}-{index}'
    return {'idempotency_key':f'{owner}:{identity}:1','owner_service':owner,
        'owner_id':identity,'job_id':identity,'job_generation':1,'model_key':model}


async def post(client,path,value,expected=(200,)):
    response=await client.post(path,json=value)
    if response.status_code not in expected:
        raise AssertionError(f'gpu_http_{response.status_code}:{path}:{response.text[:200]}')
    return response.json()


async def release(client,value):
    return await post(client,f"/v1/reservations/{value['id']}/release",{
        'node_id':value['node_id'],'node_generation':value['node_generation']})


async def case_gpu01(client,run_id,args):
    health=(await client.get('/health')).json();inventory=(await client.get('/v1/inventory')).json()['items']
    devices=[row for node in inventory for row in node['devices']]
    native=subprocess.check_output(['/usr/bin/nvidia-smi','--query-gpu=uuid',
        '--format=csv,noheader,nounits'],text=True).splitlines()
    if health['gpu_count']!=len(devices) or {row['uuid'] for row in devices}!={row.strip() for row in native}:
        raise AssertionError('gpu_inventory_mismatch')
    return {'classification':'success','gpu_count':len(devices),'uuid_unique':True,
        'policy_digest':health['policy_digest']}


async def case_gpu02(client,run_id,args):
    rows=await asyncio.gather(*(post(client,'/v1/reservations',request(run_id,'GPU02',index))
        for index in range(2)))
    try:
        identities=[row['gpu_ids'][0] for row in rows]
        if len(set(identities))!=2:raise AssertionError('gpu_concurrent_collision')
        return {'classification':'success','gpu_ids':identities,'distinct':True}
    finally:await asyncio.gather(*(release(client,row) for row in rows))


async def case_gpu03(client,run_id,args):
    value=request(run_id,'GPU03',0);first=await post(client,'/v1/reservations',value)
    try:
        second=await post(client,'/v1/reservations',value)
        if first['id']!=second['id']:raise AssertionError('gpu_idempotency_failed')
        conflict={**value,'model_key':'qwen-image-layered'}
        response=await client.post('/v1/reservations',json=conflict)
        if response.status_code!=409 or response.json().get('detail')!='gpu_reservation_conflict':
            raise AssertionError('gpu_conflict_not_rejected')
        return {'classification':'success','reservation_id':first['id'],
            'idempotent':True,'conflict_rejected':True}
    finally:await release(client,first)


def main_pid(unit):
    return int(subprocess.check_output(['systemctl','show','-p','MainPID','--value',unit],text=True).strip())


async def case_gpu04(client,run_id,args):
    value=request(run_id,'GPU04',0);first=await post(client,'/v1/reservations',value)
    old=main_pid(args.unit);subprocess.run(['systemctl','kill','--kill-who=main',
        '--signal=SIGKILL',args.unit],check=True)
    deadline=time.monotonic()+60;new=old
    while time.monotonic()<deadline:
        await asyncio.sleep(.5)
        try:new=main_pid(args.unit)
        except subprocess.CalledProcessError:continue
        if new and new!=old:
            try:
                if (await client.get('/health')).status_code==200:break
            except httpx.TransportError:pass
    if new==old:raise AssertionError('gpu_scheduler_restart_failed')
    second=await post(client,'/v1/reservations',value)
    try:
        if first['id']!=second['id'] or first['gpu_ids']!=second['gpu_ids']:
            raise AssertionError('gpu_scheduler_restart_changed_reservation')
        await post(client,f"/v1/reservations/{second['id']}/renew",{
            'node_id':second['node_id'],'node_generation':second['node_generation']})
        return {'classification':'success','old_pid':old,'new_pid':new,
            'same_reservation':True,'same_gpu':True}
    finally:await release(client,second)


async def case_gpu05(client,run_id,args):
    values=[request(run_id,'GPU05',0,'qwen-image-layered','image-inference'),
        request(run_id,'GPU05',1,'sam3','controlled-worker')]
    rows=await asyncio.gather(*(post(client,'/v1/reservations',value) for value in values))
    try:
        if rows[0]['gpu_ids']==rows[1]['gpu_ids']:raise AssertionError('gpu_consumer_collision')
        return {'classification':'success','owners':[row['owner_service'] for row in rows],
            'gpu_ids':[row['gpu_ids'][0] for row in rows],'distinct':True}
    finally:await asyncio.gather(*(release(client,row) for row in rows))


async def case_gpu06(client,run_id,args):
    rows=[];capacity_seen=False
    try:
        for index in range(16):
            response=await client.post('/v1/reservations',json=request(run_id,'GPU06',index))
            if response.status_code==409 and response.json().get('detail')=='gpu_capacity_unavailable':
                capacity_seen=True;break
            if response.status_code!=200:raise AssertionError('gpu_capacity_unexpected_response')
            rows.append(response.json())
        if not capacity_seen or not rows:raise AssertionError('gpu_capacity_boundary_not_observed')
        released=rows.pop();await release(client,released)
        replacement=await post(client,'/v1/reservations',request(run_id,'GPU06',99))
        rows.append(replacement)
        return {'classification':'success','capacity_exhausted':True,
            'reservations_before_exhaustion':len(rows),'recovered_after_release':True}
    finally:await asyncio.gather(*(release(client,row) for row in rows),return_exceptions=True)


HANDLERS={identity:globals()['case_'+identity.lower()] for identity in CASES}


async def run(args):
    base,token=environment();run_id=uuid.uuid4().hex[:12];started=time.monotonic()
    async with httpx.AsyncClient(base_url=base,headers={'Authorization':'Bearer '+token},
            timeout=30,trust_env=False) as client:
        value=await HANDLERS[args.case](client,run_id,args)
    value.update(passed=value.get('classification')=='success',case_id=args.case,run_id=run_id,
        elapsed_seconds=round(time.monotonic()-started,3))
    target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(value,ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--case',required=True,choices=CASES)
    parser.add_argument('--report',required=True);parser.add_argument('--unit',default=(
        'sandbox-harness-parallel-ali-gpu-scheduler.service'))
    asyncio.run(run(parser.parse_args()))
