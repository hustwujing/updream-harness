from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel,ConfigDict,Field,model_validator
import yaml


class GPUDevice(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    uuid:str=Field(pattern=r'^GPU-[0-9A-Fa-f-]+$')
    index:int=Field(ge=0)
    name:str=Field(min_length=1,max_length=160)
    memory_total_mb:int=Field(ge=1)
    memory_free_mb:int=Field(ge=0)
    utilization_percent:int=Field(ge=0,le=100)
    compute_mode:str='Default'
    compute_process_count:int=Field(default=0,ge=0)


class GPUNodeInventory(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    node_id:str=Field(min_length=1,max_length=160)
    generation:int=Field(ge=1)
    devices:tuple[GPUDevice,...]

    @model_validator(mode='after')
    def unique_devices(self):
        if len({row.uuid for row in self.devices})!=len(self.devices):
            raise ValueError('gpu_inventory_uuid_duplicate')
        if len({row.index for row in self.devices})!=len(self.devices):
            raise ValueError('gpu_inventory_index_duplicate')
        return self


class GPUModelPolicy(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    engine:str=Field(default='process',pattern=r'^(process|vllm-omni)$')
    mode:Literal['warm','idle_sleep','on_demand']='on_demand'
    min_replicas:int=Field(default=0,ge=0,le=32)
    max_replicas:int=Field(default=1,ge=1,le=64)
    gpus_per_replica:int=Field(default=1,ge=0,le=16)
    min_vram_mb:int=Field(default=0,ge=0)
    priority:int=Field(default=50,ge=0,le=100)
    idle_sleep_seconds:int=Field(default=300,ge=1,le=86400)
    sleep_level:int=Field(default=1,ge=1,le=2)

    @model_validator(mode='after')
    def replica_bounds(self):
        if self.min_replicas>self.max_replicas:raise ValueError('gpu_policy_replica_bounds')
        if not self.gpus_per_replica and self.mode!='on_demand':
            raise ValueError('gpu_policy_cpu_model_cannot_be_warm')
        return self


class GPUGlobalPolicy(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    allocation_mode:Literal['exclusive']='exclusive'
    strategy:Literal['best_fit','least_utilized']='best_fit'
    lease_seconds:int=Field(default=120,ge=15,le=3600)
    renew_seconds:int=Field(default=40,ge=5,le=1200)
    node_ttl_seconds:int=Field(default=30,ge=5,le=300)
    inventory_refresh_seconds:float=Field(default=2,ge=.2,le=60)
    safety_factor:float=Field(default=1.15,ge=1,le=4)
    max_utilization_percent:int=Field(default=95,ge=0,le=100)
    allowed_gpu_uuids:tuple[str,...]=()
    reserved_gpu_count:int=Field(default=0,ge=0,le=16)

    @model_validator(mode='after')
    def lease_intervals(self):
        if self.renew_seconds*2>=self.lease_seconds:
            raise ValueError('gpu_policy_renew_interval_invalid')
        return self


class GPUSchedulerPolicy(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    schema_version:Literal[1]=1
    global_policy:GPUGlobalPolicy=Field(alias='global')
    models:dict[str,GPUModelPolicy]

    @classmethod
    def load(cls,path:Path)->tuple['GPUSchedulerPolicy',str]:
        value=yaml.safe_load(path.read_text())
        policy=cls.model_validate(value)
        encoded=json.dumps(policy.model_dump(mode='json',by_alias=True),sort_keys=True,
            separators=(',',':')).encode()
        return policy,hashlib.sha256(encoded).hexdigest()


class GPUReservationRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    idempotency_key:str=Field(min_length=1,max_length=200)
    owner_service:str=Field(pattern=r'^[a-z][a-z0-9-]{1,63}$')
    owner_id:str=Field(min_length=1,max_length=160)
    job_id:str=Field(min_length=1,max_length=160)
    job_generation:int=Field(ge=0)
    model_key:str=Field(pattern=r'^[a-z0-9][a-z0-9._-]{0,99}$')
    child_profile_id:str=''
    runtime_profile_id:str=''
    harness:str='codex'
    image_digest:str=''
    cpu:int=Field(default=1,ge=1)
    memory_mb:int=Field(default=512,ge=1)
    disk_mb:int=Field(default=1024,ge=1)


class GPUReservationView(BaseModel):
    id:str
    idempotency_key:str
    owner_service:str
    owner_id:str
    job_id:str
    job_generation:int
    model_key:str
    node_id:str
    node_generation:int
    policy_digest:str
    gpu_ids:tuple[str,...]
    device_indices:tuple[int,...]
    state:str
    expires_at:str
    child_profile_id:str=''
    runtime_profile_id:str=''
    harness:str='codex'
    image_digest:str=''
    image_ref:str=''
    cpu:int=1
    memory_mb:int=512
    disk_mb:int=1024


class GPUReservationAction(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    node_id:str
    node_generation:int
