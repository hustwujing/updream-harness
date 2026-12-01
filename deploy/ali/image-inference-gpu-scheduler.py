"""Synchronous GPU Scheduler lease facade for the materialized inference service."""
from __future__ import annotations

import json
import os
import threading
import time
from urllib.error import HTTPError,URLError
from urllib.request import Request,urlopen


class GPULease:
    def __init__(self,directory,allowed,minimum_free_mb,*,job_id:str='',generation:int=1,
                 model_key:str='qwen-image-layered'):
        self.job_id=job_id;self.generation=generation;self.model_key=model_key
        self.base=os.environ.get('SANDBOX_HARNESS_GPU_SCHEDULER_URL','http://127.0.0.1:8913').rstrip('/')
        self.token=os.environ.get('SANDBOX_HARNESS_GPU_SCHEDULER_TOKEN','')
        self.reservation=None;self.gpu_index=None;self.stop=threading.Event();self.thread=None

    def _request(self,path,value):
        request=Request(self.base+path,data=json.dumps(value).encode(),method='POST',headers={
            'Content-Type':'application/json','Authorization':'Bearer '+self.token})
        try:
            with urlopen(request,timeout=20) as response:return json.loads(response.read())
        except HTTPError as exc:
            if exc.code==409:return None
            raise RuntimeError('gpu_scheduler_http_'+str(exc.code)) from None
        except URLError as exc:raise RuntimeError('gpu_scheduler_unavailable') from exc

    def _action(self,name):
        if not self.reservation:return None
        return self._request('/v1/reservations/'+self.reservation['id']+'/'+name,{
            'node_id':self.reservation['node_id'],
            'node_generation':self.reservation['node_generation']})

    def acquire(self):
        if not self.job_id:raise RuntimeError('gpu_scheduler_job_identity_missing')
        self.reservation=self._request('/v1/reservations',{
            'idempotency_key':'image-inference:'+self.job_id+':'+str(self.generation),
            'owner_service':'image-inference','owner_id':self.job_id,'job_id':self.job_id,
            'job_generation':self.generation,'model_key':self.model_key})
        if not self.reservation:return None
        indices=tuple(int(value) for value in self.reservation['device_indices'])
        if not indices:return None
        self.gpu_index=indices[0];self._action('running')
        def heartbeat():
            while not self.stop.wait(40):
                try:self._action('renew')
                except Exception:return
        self.thread=threading.Thread(target=heartbeat,daemon=True);self.thread.start()
        return self.gpu_index

    def release(self):
        self.stop.set()
        if self.thread:self.thread.join(2)
        try:self._action('release')
        finally:self.reservation=None;self.gpu_index=None


class GPULeaseGroup(GPULease):
    def __init__(self,directory,allowed,minimum_free_mb,count,**kwargs):
        super().__init__(directory,allowed,minimum_free_mb,**kwargs)
        self.count=max(1,count);self.gpu_indices=()

    def acquire(self):
        first=super().acquire()
        if first is None:return None
        self.gpu_indices=tuple(int(value) for value in self.reservation['device_indices'])
        if len(self.gpu_indices)!=self.count:
            self.release();return None
        return self.gpu_indices

    def release(self):
        super().release();self.gpu_indices=()
