from __future__ import annotations

import re

from pydantic import BaseModel,ConfigDict,Field

from sandbox_harness.common.contracts.persistent_workspace import (
    PersistentWorkspacePolicy)


class AliyunAgenticFSOptions(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)

    team_id:str=Field(pattern=r'^[0-9a-f-]{36}$')
    region:str=Field(pattern=r'^cn-[a-z0-9-]+$')
    azone:str=Field(pattern=r'^cn-[a-z0-9-]+-[a-z]$')
    vpc_id:str=Field(pattern=r'^vpc-[a-z0-9]+$')
    vswitch_id:str=Field(pattern=r'^vsw-[a-z0-9]+$')
    security_group_id:str=Field(pattern=r'^sg-[a-z0-9]+$')
    role_arn:str=Field(pattern=r'^acs:ram::[0-9]{1,32}:role/[A-Za-z0-9+=,.@_-]{1,64}$')
    uid:int=Field(ge=0,le=65534)
    gid:int=Field(ge=0,le=65534)
    resource_prefix:str=Field(pattern=r'^[a-z][a-z0-9-]{1,48}[a-z0-9]$')
    maintenance_template_id:str=Field(min_length=1,max_length=160)
    nas_endpoint:str=''
    sandbox_endpoint:str=''

    @classmethod
    def from_policy(cls,policy:PersistentWorkspacePolicy)->'AliyunAgenticFSOptions':
        if policy.provider!='aliyun-agenticfs':
            raise ValueError('aliyun_persistent_workspace_provider_invalid')
        if not re.fullmatch(r'[a-z0-9]{8,64}',policy.authority_id):
            raise ValueError('aliyun_persistent_workspace_authority_invalid')
        return cls.model_validate(policy.provider_options)
