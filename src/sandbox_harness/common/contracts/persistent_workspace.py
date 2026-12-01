from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path,PurePosixPath
import re
from typing import Awaitable,Callable,Literal,Mapping,Protocol

from pydantic import BaseModel,ConfigDict,Field,JsonValue,model_validator
import yaml


_PROVIDER=re.compile(r'^[a-z][a-z0-9-]{1,63}$')
_HEX64=re.compile(r'^[0-9a-f]{64}$')
_VOLUME=re.compile(r'^[a-z0-9][a-z0-9-]{0,126}[a-z0-9]$')


def _mount_path(value:str)->str:
    if not isinstance(value,str) or not value.startswith('/') or len(value)>128:
        raise ValueError('persistent_workspace_mount_path_invalid')
    path=PurePosixPath(value)
    if (path.as_posix()!=value or len(path.parts)<3 or path.parts[1] not in {
            'mnt','data','home','tmp'} or any(part in {'','.','..'} or part.startswith('.')
                for part in path.parts[1:])):
        raise ValueError('persistent_workspace_mount_path_invalid')
    return value


class _Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)


class ProvisioningPolicy(_Strict):
    registration_trigger:bool=True
    sandbox_access_trigger:bool=True
    background_backfill_enabled:bool=False
    concurrency:int=Field(default=2,ge=1,le=32)
    retry_attempts:int=Field(default=10,ge=1,le=100)
    retry_initial_seconds:int=Field(default=30,ge=1,le=3600)
    retry_backoff_multiplier:float=Field(default=2,ge=1,le=4)
    retry_max_seconds:int=Field(default=3600,ge=1,le=86400)

    @model_validator(mode='after')
    def retry_bounds(self):
        if self.retry_max_seconds<self.retry_initial_seconds:
            raise ValueError('persistent_workspace_retry_bounds_invalid')
        return self


class QuotaPolicy(_Strict):
    initial_bytes:int=Field(ge=1024**3,le=1024**5)
    initial_files:int=Field(ge=10_000,le=1_000_000_000)
    auto_expand:bool=True
    expand_ratio:float=Field(default=1.5,ge=1,le=4)
    expand_min_bytes:int=Field(default=10*1024**3,ge=1024**3,le=1024**5)
    maximum_bytes:int=Field(ge=1024**3,le=1024**5)

    @model_validator(mode='after')
    def bounds(self):
        if self.maximum_bytes<self.initial_bytes:
            raise ValueError('persistent_workspace_quota_bounds_invalid')
        return self


class GCPolicy(_Strict):
    interval_seconds:int=Field(default=3600,ge=60,le=86400)
    start_ratio:float=Field(default=.8,gt=0,lt=1)
    emergency_ratio:float=Field(default=.95,gt=0,le=1)
    staging_ttl_seconds:int=Field(default=3600,ge=60,le=7*86400)
    superseded_generations:int=Field(default=2,ge=0,le=100)
    acceleration_grace_seconds:int=Field(default=7*86400,ge=60,le=365*86400)
    delete_batch_size:int=Field(default=1000,ge=1,le=100_000)
    concurrency:int=Field(default=2,ge=1,le=32)

    @model_validator(mode='after')
    def thresholds(self):
        if self.start_ratio>=self.emergency_ratio:
            raise ValueError('persistent_workspace_gc_thresholds_invalid')
        return self


class MaintenancePolicy(_Strict):
    sandbox_timeout_seconds:int=Field(default=600,ge=60,le=3600)
    concurrency:int=Field(default=2,ge=1,le=16)


class PersistentWorkspacePolicy(_Strict):
    schema_version:Literal[1]=1
    enabled:bool=False
    provider:str=Field(default='aliyun-agenticfs',pattern=r'^[a-z][a-z0-9-]{1,63}$')
    authority_id:str=Field(min_length=1,max_length=160,pattern=r'^[A-Za-z0-9._:-]+$')
    sandbox_providers:tuple[str,...]=('aliyun',)
    fallback:Literal['cas']='cas'
    provision_for:Literal['authenticated_users']='authenticated_users'
    mount_dir:str='/mnt/updream'
    provisioning:ProvisioningPolicy=Field(default_factory=ProvisioningPolicy)
    provider_options:dict[str,JsonValue]=Field(default_factory=dict)
    quota:QuotaPolicy
    gc:GCPolicy=Field(default_factory=GCPolicy)
    maintenance:MaintenancePolicy=Field(default_factory=MaintenancePolicy)

    @model_validator(mode='after')
    def boundaries(self):
        object.__setattr__(self,'mount_dir',_mount_path(self.mount_dir))
        encoded=json.dumps(self.provider_options,sort_keys=True,separators=(',',':'))
        if (not self.sandbox_providers or len(set(self.sandbox_providers))!=len(self.sandbox_providers)
                or any(not _PROVIDER.fullmatch(value) for value in self.sandbox_providers)):
            raise ValueError('persistent_workspace_sandbox_providers_invalid')
        if len(self.provider_options)>128 or len(encoded.encode())>64*1024:
            raise ValueError('persistent_workspace_provider_options_too_large')
        return self

    def digest(self)->str:
        encoded=json.dumps(self.model_dump(mode='json'),sort_keys=True,
            separators=(',',':')).encode()
        return hashlib.sha256(encoded).hexdigest()

    @classmethod
    def load(cls,path:Path)->tuple['PersistentWorkspacePolicy',str]:
        value=yaml.safe_load(path.read_text())
        policy=cls.model_validate(value)
        return policy,policy.digest()


@dataclass(frozen=True)
class PersistentWorkspaceMount:
    provider:str
    binding_id:str
    generation:int
    mount_ref:str
    mount_dir:str
    policy_digest:str

    def __post_init__(self):
        if not isinstance(self.provider,str) or not _PROVIDER.fullmatch(self.provider):
            raise ValueError('persistent_workspace_provider_invalid')
        if not isinstance(self.binding_id,str) or not _HEX64.fullmatch(self.binding_id):
            raise ValueError('persistent_workspace_binding_id_invalid')
        if type(self.generation) is not int or self.generation<0:
            raise ValueError('persistent_workspace_generation_invalid')
        if not isinstance(self.mount_ref,str) or not _VOLUME.fullmatch(self.mount_ref):
            raise ValueError('persistent_workspace_mount_ref_invalid')
        object.__setattr__(self,'mount_dir',_mount_path(self.mount_dir))
        if not isinstance(self.policy_digest,str) or not _HEX64.fullmatch(self.policy_digest):
            raise ValueError('persistent_workspace_policy_digest_invalid')

    def to_mapping(self)->dict[str,str|int]:
        return {'provider':self.provider,'binding_id':self.binding_id,
            'generation':self.generation,'mount_ref':self.mount_ref,
            'mount_dir':self.mount_dir,'policy_digest':self.policy_digest}

    @classmethod
    def from_mapping(cls,value)->'PersistentWorkspaceMount':
        return cls(provider=value.get('provider',''),binding_id=value.get('binding_id',''),
            generation=value.get('generation',-1),mount_ref=value.get('mount_ref',''),
            mount_dir=value.get('mount_dir',''),policy_digest=value.get('policy_digest',''))


WorkspaceCheckpoint=Callable[[str,str,dict],Awaitable[dict]]


@dataclass(frozen=True)
class PersistentWorkspaceProviderResult:
    mount_ref:str
    external_state:Mapping[str,JsonValue]


class PersistentWorkspaceProviderPending(RuntimeError):
    def __init__(self,error_code:str,retry_seconds:int):
        super().__init__(error_code)
        if (not re.fullmatch(r'[a-z][a-z0-9_]{1,79}',error_code)
                or not 1<=retry_seconds<=86400):
            raise ValueError('persistent_workspace_provider_pending_invalid')
        self.error_code=error_code;self.retry_seconds=retry_seconds


class PersistentWorkspaceProvider(Protocol):
    provider:str
    async def advance(self,policy:PersistentWorkspacePolicy,binding:dict,operation:dict,
                      checkpoint:WorkspaceCheckpoint)->PersistentWorkspaceProviderResult:...
    async def expand(self,policy:PersistentWorkspacePolicy,binding:dict,operation:dict,
                     checkpoint:WorkspaceCheckpoint)->PersistentWorkspaceProviderResult:...
    async def gc(self,policy:PersistentWorkspacePolicy,binding:dict,operation:dict,
                 checkpoint:WorkspaceCheckpoint)->PersistentWorkspaceProviderResult:...
    async def delete(self,policy:PersistentWorkspacePolicy,binding:dict,operation:dict,
                     checkpoint:WorkspaceCheckpoint)->PersistentWorkspaceProviderResult:...
    async def aclose(self)->None:...
