from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime

import httpx

from sandbox_harness.common.contracts.gpu_scheduler import (
    GPUReservationAction,GPUReservationRequest,GPUReservationView)
from sandbox_harness.common.scheduling.scheduler import ResourceRequest,ResourceReservation


class GPUSchedulerClient:
    def __init__(self,base_url:str,token:str,*,owner_service:str,renew_seconds:float=40,
                 transport=None):
        self.base_url=base_url.rstrip('/');self.token=token;self.owner_service=owner_service
        self.renew_seconds=max(1,float(renew_seconds));self.transport=transport

    async def _request(self,method,path,*,json=None,allow_capacity=False):
        async with httpx.AsyncClient(base_url=self.base_url,
                headers={'Authorization':'Bearer '+self.token},timeout=20,
                trust_env=False,transport=self.transport) as client:
            response=await client.request(method,path,json=json)
        if allow_capacity and response.status_code==409 and response.json().get('detail')=='gpu_capacity_unavailable':
            raise RuntimeError('no_compatible_node_capacity')
        response.raise_for_status();return response.json()

    @staticmethod
    def _view(value:dict)->ResourceReservation:
        row=GPUReservationView.model_validate(value)
        return ResourceReservation(id=row.id,job_id=row.job_id,job_generation=row.job_generation,
            node_id=row.node_id,node_generation=row.node_generation,
            child_profile_id=row.child_profile_id,runtime_profile_id=row.runtime_profile_id,
            harness=row.harness,image_digest=row.image_digest,image_ref=row.image_ref,
            cpu=row.cpu,memory_mb=row.memory_mb,disk_mb=row.disk_mb,gpu_ids=row.gpu_ids,
            state=row.state,expires_at=datetime.fromisoformat(row.expires_at))

    async def reserve(self,job_id:str,job_generation:int,request:ResourceRequest)->ResourceReservation:
        value=GPUReservationRequest(idempotency_key=(self.owner_service+':'+job_id+':'+str(job_generation)),
            owner_service=self.owner_service,owner_id=job_id,job_id=job_id,
            job_generation=job_generation,model_key=request.child_profile_id,
            child_profile_id=request.child_profile_id,runtime_profile_id=request.runtime_profile_id,
            harness=request.harness,image_digest=request.image_digest,cpu=request.cpu,
            memory_mb=request.memory_mb,disk_mb=request.disk_mb)
        return self._view(await self._request('POST','/v1/reservations',
            json=value.model_dump(mode='json'),allow_capacity=True))

    async def active_reservation(self,job_id:str)->ResourceReservation|None:
        value=await self._request('GET','/v1/reservations/jobs/'+self.owner_service+'/'+job_id)
        return self._view(value) if value else None

    async def _action(self,reservation_id,node_id,node_generation,action):
        value=GPUReservationAction(node_id=node_id,node_generation=node_generation)
        return self._view(await self._request('POST',f'/v1/reservations/{reservation_id}/{action}',
            json=value.model_dump(mode='json')))

    async def mark_running(self,reservation_id,node_id,node_generation):
        return await self._action(reservation_id,node_id,node_generation,'running')

    async def renew(self,reservation_id,node_id,node_generation):
        return await self._action(reservation_id,node_id,node_generation,'renew')

    async def release(self,reservation_id,node_id,node_generation):
        value=await self._action(reservation_id,node_id,node_generation,'release')
        return value.state=='released'

    async def reservation_released(self,reservation_id,node_id,node_generation,**_):
        try:value=await self._request('GET','/v1/reservations/'+reservation_id)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code==404:return False
            raise
        return value.get('state')=='released'

    @asynccontextmanager
    async def hold(self,reservation_id,node_id,node_generation):
        await self.renew(reservation_id,node_id,node_generation)
        owner=asyncio.current_task();lost=asyncio.Event()
        async def heartbeat():
            while True:
                await asyncio.sleep(self.renew_seconds)
                try:await self.renew(reservation_id,node_id,node_generation)
                except Exception:lost.set();owner.cancel();return
        task=asyncio.create_task(heartbeat(),name='gpu-lease-'+reservation_id)
        try:yield
        except asyncio.CancelledError as exc:
            if lost.is_set():raise RuntimeError('resource_reservation_lost') from exc
            raise
        finally:task.cancel();await asyncio.gather(task,return_exceptions=True)
