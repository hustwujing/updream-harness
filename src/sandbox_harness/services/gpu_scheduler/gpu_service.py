from __future__ import annotations

import asyncio
import csv
import hmac
import os
from pathlib import Path
import signal
import subprocess
import time

from fastapi import Depends,FastAPI,Header,HTTPException
import uvicorn
from pydantic import Field
from pydantic_settings import BaseSettings,SettingsConfigDict

from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.contracts.gpu_scheduler import (
    GPUDevice,GPUNodeInventory,GPUReservationAction,GPUReservationRequest,
    GPUReservationView,GPUSchedulerPolicy)
from sandbox_harness.common.observability.observability import configure,event
from .repository import GPURepository


class GPUServiceSettings(BaseSettings):
    model_config=SettingsConfigDict(env_prefix='SANDBOX_HARNESS_',env_file=None,extra='ignore')
    data_root:Path=Path('.data')
    gpu_scheduler_bind_host:str='127.0.0.1'
    gpu_scheduler_bind_port:int=Field(default=8913,ge=1,le=65535)
    gpu_scheduler_token:str=Field(min_length=32)
    gpu_scheduler_node_id:str=Field(default='local-gpu-node',pattern=r'^[A-Za-z0-9._-]{1,160}$')
    gpu_scheduler_policy_path:Path


def discover_gpus()->tuple[GPUDevice,...]:
    try:
        output=subprocess.check_output(['/usr/bin/nvidia-smi',
            '--query-gpu=index,uuid,name,memory.total,memory.free,utilization.gpu,compute_mode',
            '--format=csv,noheader,nounits'],text=True,stderr=subprocess.STDOUT,timeout=8)
    except (OSError,subprocess.SubprocessError):return ()
    processes={}
    try:
        applications=subprocess.check_output(['/usr/bin/nvidia-smi',
            '--query-compute-apps=gpu_uuid,pid','--format=csv,noheader,nounits'],
            text=True,stderr=subprocess.STDOUT,timeout=8)
        for row in csv.reader(applications.splitlines(),skipinitialspace=True):
            if row and row[0]:processes[row[0]]=processes.get(row[0],0)+1
    except (OSError,subprocess.SubprocessError):pass
    result=[]
    for row in csv.reader(output.splitlines(),skipinitialspace=True):
        if len(row)!=7:continue
        index,uuid,name,total,free,utilization,mode=row
        result.append(GPUDevice(uuid=uuid,index=int(index),name=name,
            memory_total_mb=int(total),memory_free_mb=int(free),
            utilization_percent=int(utilization),compute_mode=mode,
            compute_process_count=processes.get(uuid,0)))
    return tuple(result)


def create_app(settings:GPUServiceSettings|None=None,repository:GPURepository|None=None)->FastAPI:
    settings=settings or GPUServiceSettings()
    policy,policy_digest=GPUSchedulerPolicy.load(settings.gpu_scheduler_policy_path)
    repo=repository
    if repo is None:
        database=DatabaseSettings().for_service('gpu-scheduler')['gpu']
        repo=GPURepository(database)
    token=settings.gpu_scheduler_token
    if len(token)<32:raise ValueError('gpu_scheduler_token_required')
    generation=int(time.time());stop=asyncio.Event();inventory_task=None

    async def authorize(authorization:str=Header(default='')):
        expected='Bearer '+token
        if not hmac.compare_digest(authorization,expected):
            raise HTTPException(401,'gpu_scheduler_authentication_failed')

    async def inventory_loop():
        while not stop.is_set():
            try:
                value=GPUNodeInventory(node_id=settings.gpu_scheduler_node_id,
                    generation=generation,devices=await asyncio.to_thread(discover_gpus))
                await repo.register_node(value)
                await repo.reconcile_expired({row.uuid for row in value.devices
                    if row.compute_process_count>0})
            except Exception as exc:event('gpu.scheduler.inventory.failed',level=40,exc=exc)
            try:await asyncio.wait_for(stop.wait(),policy.global_policy.inventory_refresh_seconds)
            except asyncio.TimeoutError:pass

    from contextlib import asynccontextmanager
    @asynccontextmanager
    async def lifespan(_:FastAPI):
        nonlocal inventory_task
        await repo.initialize();await repo.register_node(GPUNodeInventory(
            node_id=settings.gpu_scheduler_node_id,generation=generation,
            devices=await asyncio.to_thread(discover_gpus)))
        inventory_task=asyncio.create_task(inventory_loop(),name='gpu-inventory')
        yield
        stop.set();inventory_task.cancel();await asyncio.gather(inventory_task,return_exceptions=True)
        await repo.close()

    app=FastAPI(title='Sandbox Harness GPU Scheduler',lifespan=lifespan)
    app.state.repository=repo;app.state.policy=policy;app.state.policy_digest=policy_digest

    @app.get('/health')
    async def health():
        available=await repo.healthcheck();inventory=await repo.inventory()
        return {'status':'ok' if available else 'unavailable','policy_digest':policy_digest,
            'node_id':settings.gpu_scheduler_node_id,
            'gpu_count':sum(len(value.devices) for value in inventory)}

    @app.get('/v1/inventory',dependencies=[Depends(authorize)])
    async def inventory():return {'items':[value.model_dump(mode='json') for value in await repo.inventory()]}

    @app.post('/v1/reservations',response_model=GPUReservationView,
              dependencies=[Depends(authorize)])
    async def reserve(value:GPUReservationRequest):
        try:return await repo.reserve(value,policy,policy_digest)
        except KeyError as exc:raise HTTPException(422,str(exc)) from exc
        except RuntimeError as exc:
            status=409 if str(exc) in {'gpu_capacity_unavailable','gpu_reservation_conflict'} else 500
            raise HTTPException(status,str(exc)) from exc

    @app.get('/v1/reservations/jobs/{owner_service}/{job_id}',
             response_model=GPUReservationView|None,dependencies=[Depends(authorize)])
    async def active(owner_service:str,job_id:str):return await repo.active_for_job(owner_service,job_id)

    @app.get('/v1/reservations/{identity}',response_model=GPUReservationView,
             dependencies=[Depends(authorize)])
    async def reservation(identity:str):
        value=await repo.get(identity)
        if not value:raise HTTPException(404,'gpu_reservation_not_found')
        return value

    async def transition(identity:str,value:GPUReservationAction,state:str):
        try:return await repo.transition(identity,value.node_id,value.node_generation,state,
            policy.global_policy.lease_seconds)
        except RuntimeError as exc:raise HTTPException(409,str(exc)) from exc

    @app.post('/v1/reservations/{identity}/running',response_model=GPUReservationView,
              dependencies=[Depends(authorize)])
    async def running(identity:str,value:GPUReservationAction):return await transition(identity,value,'running')

    @app.post('/v1/reservations/{identity}/renew',response_model=GPUReservationView,
              dependencies=[Depends(authorize)])
    async def renew(identity:str,value:GPUReservationAction):return await transition(identity,value,'running')

    @app.post('/v1/reservations/{identity}/release',response_model=GPUReservationView,
              dependencies=[Depends(authorize)])
    async def release(identity:str,value:GPUReservationAction):return await transition(identity,value,'released')
    return app


def run()->None:
    settings=GPUServiceSettings();configure('gpu-scheduler',settings.data_root/'logs')
    app=create_app(settings)
    uvicorn.run(app,host=settings.gpu_scheduler_bind_host,port=settings.gpu_scheduler_bind_port,
        access_log=False)


if __name__=='__main__':run()
