from __future__ import annotations

import asyncio
import json
import re
import shlex
from typing import Protocol

from sandbox_harness.common.contracts.persistent_workspace import (
    PersistentWorkspacePolicy,PersistentWorkspaceProviderPending,
    PersistentWorkspaceProviderResult,WorkspaceCheckpoint)
from sandbox_harness.common.sandbox.aliyun_persistent_workspace import (
    AliyunAgenticFSOptions)


class AliyunWorkspaceControlClient(Protocol):
    async def create_space(self,*,path:str,client_token:str,quota_bytes:int,
                           quota_files:int)->dict:...
    async def list_spaces(self)->list[dict]:...
    async def create_access_point(self,*,space_id:str,name:str)->dict:...
    async def list_access_points(self)->list[dict]:...
    async def get_access_point(self,access_point_id:str)->dict:...
    async def create_volume(self,*,name:str,server_addr:str,uid:int,gid:int)->dict:...
    async def list_volumes(self,name:str)->list[dict]:...
    async def set_space_quota(self,*,space_id:str,client_token:str,
                              quota_bytes:int,quota_files:int)->None:...
    async def delete_thread_data(self,*,operation_id:str,mount_ref:str,mount_dir:str,
                                 thread_id:str)->None:...
    async def delete_volume(self,volume_id:str)->None:...
    async def delete_access_point(self,access_point_id:str)->None:...
    async def delete_space(self,space_id:str,client_token:str)->None:...
    async def aclose(self)->None:...


def _value(row:dict,*names,default=''):
    for name in names:
        if row.get(name) not in (None,''):return row[name]
    return default


class AliyunAgenticFSProvider:
    provider='aliyun-agenticfs'

    def __init__(self,client:AliyunWorkspaceControlClient):self.client=client

    @staticmethod
    def _identity(binding,options):
        suffix=binding['id'][:24]
        return {'space_path':'/u'+binding['id'][:40]+'/',
            'space_client_token':binding['id'],
            'access_point_name':options.resource_prefix+'-ap-'+suffix,
            'volume_name':options.resource_prefix+'-volume-'+suffix}

    async def advance(self,policy:PersistentWorkspacePolicy,binding:dict,operation:dict,
                      checkpoint:WorkspaceCheckpoint)->PersistentWorkspaceProviderResult:
        options=AliyunAgenticFSOptions.from_policy(policy)
        phase=operation['phase'];external=dict(operation.get('external_state') or {})
        identity=self._identity(binding,options)
        for key,value in identity.items():external.setdefault(key,value)

        if phase=='START':
            operation=await checkpoint('START','SPACE_SENDING',external);phase='SPACE_SENDING'
            try:
                row=await self.client.create_space(path=external['space_path'],
                    client_token=external['space_client_token'],quota_bytes=binding['quota_bytes'],
                    quota_files=binding['quota_files'])
            except Exception as exc:
                raise PersistentWorkspaceProviderPending(
                    'persistent_workspace_reconciliation_pending',5) from exc
            external['space_id']=_value(row,'AgenticSpaceId','agenticSpaceId')
            if not external['space_id']:
                raise PersistentWorkspaceProviderPending(
                    'persistent_workspace_reconciliation_pending',5)
            operation=await checkpoint('SPACE_SENDING','SPACE_WAITING',external)
            raise PersistentWorkspaceProviderPending('persistent_workspace_provisioning',3)

        if phase=='SPACE_SENDING':
            rows=await self.client.list_spaces()
            match=next((row for row in rows if _value(row,'FileSystemPath','fileSystemPath')==
                external['space_path']),None)
            if not match:
                raise PersistentWorkspaceProviderPending(
                    'persistent_workspace_reconciliation_pending',5)
            external['space_id']=_value(match,'AgenticSpaceId','agenticSpaceId')
            operation=await checkpoint('SPACE_SENDING','SPACE_WAITING',external)
            raise PersistentWorkspaceProviderPending('persistent_workspace_provisioning',3)

        if phase=='SPACE_WAITING':
            rows=await self.client.list_spaces()
            match=next((row for row in rows if _value(row,'AgenticSpaceId','agenticSpaceId')==
                external.get('space_id')),None)
            if not match or str(_value(match,'Status','status')).lower() not in {
                    'running','active','available'}:
                raise PersistentWorkspaceProviderPending('persistent_workspace_provisioning',3)
            operation=await checkpoint('SPACE_WAITING','ACCESS_POINT_SENDING',external)
            try:
                row=await self.client.create_access_point(space_id=external['space_id'],
                    name=external['access_point_name'])
            except Exception as exc:
                raise PersistentWorkspaceProviderPending(
                    'persistent_workspace_reconciliation_pending',5) from exc
            external['access_point_id']=_value(row,'AccessPointId','accessPointId')
            external['access_point_domain']=_value(row,'AccessPointDomain','accessPointDomain')
            if not external['access_point_id']:
                raise PersistentWorkspaceProviderPending(
                    'persistent_workspace_reconciliation_pending',5)
            operation=await checkpoint('ACCESS_POINT_SENDING','ACCESS_POINT_WAITING',external)
            raise PersistentWorkspaceProviderPending('persistent_workspace_provisioning',3)

        if phase=='ACCESS_POINT_SENDING':
            rows=await self.client.list_access_points()
            match=next((row for row in rows if (
                _value(row,'AccessPointName','accessPointName')==external['access_point_name']
                and _value(row,'AgenticSpaceId','agenticSpaceId')==external['space_id'])),None)
            if not match:
                raise PersistentWorkspaceProviderPending(
                    'persistent_workspace_reconciliation_pending',5)
            external['access_point_id']=_value(match,'AccessPointId','accessPointId')
            external['access_point_domain']=_value(match,'AccessPointDomain','accessPointDomain',
                'DomainName','domainName')
            operation=await checkpoint('ACCESS_POINT_SENDING','ACCESS_POINT_WAITING',external)
            raise PersistentWorkspaceProviderPending('persistent_workspace_provisioning',3)

        if phase=='ACCESS_POINT_WAITING':
            row=await self.client.get_access_point(external['access_point_id'])
            if str(_value(row,'Status','status')).lower()!='active':
                raise PersistentWorkspaceProviderPending('persistent_workspace_provisioning',3)
            external['access_point_domain']=external.get('access_point_domain') or _value(
                row,'AccessPointDomain','accessPointDomain','DomainName','domainName')
            if not external['access_point_domain']:
                raise PersistentWorkspaceProviderPending(
                    'persistent_workspace_reconciliation_pending',5)
            operation=await checkpoint('ACCESS_POINT_WAITING','VOLUME_SENDING',external)
            try:
                row=await self.client.create_volume(name=external['volume_name'],
                    server_addr=external['access_point_domain']+':/',uid=options.uid,gid=options.gid)
            except Exception as exc:
                raise PersistentWorkspaceProviderPending(
                    'persistent_workspace_reconciliation_pending',5) from exc
            external['volume_id']=_value(row,'volumeID','VolumeId')
            if not external['volume_id']:
                raise PersistentWorkspaceProviderPending(
                    'persistent_workspace_reconciliation_pending',5)
            operation=await checkpoint('VOLUME_SENDING','VOLUME_WAITING',external)
            raise PersistentWorkspaceProviderPending('persistent_workspace_provisioning',3)

        if phase=='VOLUME_SENDING':
            rows=await self.client.list_volumes(external['volume_name'])
            match=next((row for row in rows if _value(row,'volumeName','VolumeName')==
                external['volume_name']),None)
            if not match:
                raise PersistentWorkspaceProviderPending(
                    'persistent_workspace_reconciliation_pending',5)
            external['volume_id']=_value(match,'volumeID','VolumeId')
            operation=await checkpoint('VOLUME_SENDING','VOLUME_WAITING',external)
            raise PersistentWorkspaceProviderPending('persistent_workspace_provisioning',3)

        if phase=='VOLUME_WAITING':
            rows=await self.client.list_volumes(external['volume_name'])
            match=next((row for row in rows if _value(row,'volumeID','VolumeId')==
                external.get('volume_id')),None)
            if not match or str(_value(match,'status','Status')).lower() not in {
                    'available','active','ready'}:
                raise PersistentWorkspaceProviderPending('persistent_workspace_provisioning',3)
            return PersistentWorkspaceProviderResult(external['volume_name'],external)

        raise RuntimeError('persistent_workspace_provider_phase_invalid')

    async def expand(self,policy:PersistentWorkspacePolicy,binding:dict,operation:dict,
                     checkpoint:WorkspaceCheckpoint)->PersistentWorkspaceProviderResult:
        AliyunAgenticFSOptions.from_policy(policy)
        external=dict(binding.get('external_state') or {})
        space_id=external.get('space_id');request=operation.get('request') or {}
        if not space_id or not request.get('target_bytes'):
            raise RuntimeError('persistent_workspace_expand_identity_missing')
        if operation['phase']=='START':
            operation=await checkpoint('START','QUOTA_SENDING',external)
        elif operation['phase']!='QUOTA_SENDING':
            raise RuntimeError('persistent_workspace_provider_phase_invalid')
        try:
            await self.client.set_space_quota(space_id=space_id,
                client_token=operation['id'],quota_bytes=int(request['target_bytes']),
                quota_files=int(request['target_files']))
        except Exception as exc:
            raise PersistentWorkspaceProviderPending(
                'persistent_workspace_reconciliation_pending',5) from exc
        operation=await checkpoint('QUOTA_SENDING','QUOTA_ACCEPTED',external)
        return PersistentWorkspaceProviderResult(binding['mount_ref'],operation['external_state'])

    async def gc(self,policy:PersistentWorkspacePolicy,binding:dict,operation:dict,
                 checkpoint:WorkspaceCheckpoint)->PersistentWorkspaceProviderResult:
        AliyunAgenticFSOptions.from_policy(policy);request=operation.get('request') or {}
        if (request.get('action')!='delete_thread'
                or not re.fullmatch(r'[A-Za-z0-9._-]{1,160}',str(request.get('thread_id') or ''))):
            raise RuntimeError('persistent_workspace_gc_request_invalid')
        if operation['phase']=='START':
            operation=await checkpoint('START','DELETE_SENDING',binding['external_state'])
        elif operation['phase']!='DELETE_SENDING':
            raise RuntimeError('persistent_workspace_provider_phase_invalid')
        try:
            await self.client.delete_thread_data(operation_id=operation['id'],
                mount_ref=binding['mount_ref'],mount_dir=policy.mount_dir,
                thread_id=request['thread_id'])
        except Exception as exc:
            raise PersistentWorkspaceProviderPending(
                'persistent_workspace_reconciliation_pending',5) from exc
        operation=await checkpoint('DELETE_SENDING','DELETE_ACCEPTED',
            binding['external_state'])
        return PersistentWorkspaceProviderResult(binding['mount_ref'],operation['external_state'])

    async def delete(self,policy:PersistentWorkspacePolicy,binding:dict,operation:dict,
                     checkpoint:WorkspaceCheckpoint)->PersistentWorkspaceProviderResult:
        AliyunAgenticFSOptions.from_policy(policy)
        external=dict(binding.get('external_state') or {});phase=operation['phase']
        if phase=='START':
            operation=await checkpoint('START','VOLUME_DELETE_SENDING',external)
            phase='VOLUME_DELETE_SENDING'
        if phase=='VOLUME_DELETE_SENDING':
            rows=await self.client.list_volumes(external.get('volume_name') or binding['mount_ref'])
            match=next((row for row in rows if _value(row,'volumeID','VolumeId')==
                external.get('volume_id')),None)
            if match:
                await self.client.delete_volume(external['volume_id'])
                raise PersistentWorkspaceProviderPending('persistent_workspace_cleanup_pending',3)
            operation=await checkpoint('VOLUME_DELETE_SENDING','ACCESS_POINT_DELETE_SENDING',
                external);phase='ACCESS_POINT_DELETE_SENDING'
        if phase=='ACCESS_POINT_DELETE_SENDING':
            rows=await self.client.list_access_points()
            match=next((row for row in rows if _value(row,'AccessPointId','accessPointId')==
                external.get('access_point_id')),None)
            if match:
                await self.client.delete_access_point(external['access_point_id'])
                raise PersistentWorkspaceProviderPending('persistent_workspace_cleanup_pending',3)
            operation=await checkpoint('ACCESS_POINT_DELETE_SENDING','SPACE_DELETE_SENDING',
                external);phase='SPACE_DELETE_SENDING'
        if phase=='SPACE_DELETE_SENDING':
            rows=await self.client.list_spaces()
            match=next((row for row in rows if _value(row,'AgenticSpaceId','agenticSpaceId')==
                external.get('space_id')),None)
            if match:
                await self.client.delete_space(external['space_id'],operation['id'])
                raise PersistentWorkspaceProviderPending('persistent_workspace_cleanup_pending',3)
            operation=await checkpoint('SPACE_DELETE_SENDING','DELETE_ACCEPTED',external)
            return PersistentWorkspaceProviderResult('',operation['external_state'])
        raise RuntimeError('persistent_workspace_provider_phase_invalid')

    async def aclose(self):await self.client.aclose()


class AliyunWorkspaceOpenAPIClient:
    def __init__(self,*,access_key_id:str,access_key_secret:str,security_token:str,
                 policy:PersistentWorkspacePolicy,e2b_api_key:str,e2b_api_url:str,
                 e2b_domain:str):
        if not access_key_id or not access_key_secret:
            raise ValueError('aliyun_persistent_workspace_credentials_required')
        from alibabacloud_tea_openapi import models as open_api
        from alibabacloud_tea_util import models as tea_util
        from alibabacloud_nas20170626.client import Client as NasClient
        from alibabacloud_nas20170626 import models as nas_models
        from alibabacloud_sandbox20260820.client import Client as SandboxClient
        from alibabacloud_sandbox20260820 import models as sandbox_models
        options=AliyunAgenticFSOptions.from_policy(policy)
        def config(endpoint):
            return open_api.Config(access_key_id=access_key_id,
                access_key_secret=access_key_secret,security_token=security_token or None,
                region_id=options.region,endpoint=endpoint)
        self.options=options;self.file_system_id=policy.authority_id
        self.e2b_options={'api_key':e2b_api_key,'api_url':e2b_api_url,
            'domain':e2b_domain,'request_timeout':90}
        self.nas=NasClient(config(options.nas_endpoint or
            f'nas.{options.region}.aliyuncs.com'))
        self.sandbox=SandboxClient(config(options.sandbox_endpoint or
            f'sandbox.{options.region}.aliyuncs.com'))
        self.nasm=nas_models;self.sm=sandbox_models;self.tea_util=tea_util

    def _runtime(self):
        return self.tea_util.RuntimeOptions(connect_timeout=10_000,read_timeout=60_000,
            autoretry=False)

    async def create_space(self,*,path,client_token,quota_bytes,quota_files):
        request=self.nasm.CreateAgenticSpaceRequest(file_system_id=self.file_system_id,
            file_system_path=path,azone=self.options.azone,client_token=client_token,
            quota=self.nasm.CreateAgenticSpaceRequestQuota(size_limit=quota_bytes,
                file_count_limit=quota_files))
        response=await asyncio.to_thread(self.nas.create_agentic_space_with_options,
            request,self._runtime())
        return response.body.to_map()

    async def list_spaces(self):
        request=self.nasm.DescribeAgenticSpacesRequest(file_system_id=self.file_system_id,
            max_results=100)
        response=await asyncio.to_thread(self.nas.describe_agentic_spaces_with_options,
            request,self._runtime())
        return (response.body.to_map().get('AgenticSpaces') or {}).get('AgenticSpace') or []

    async def create_access_point(self,*,space_id,name):
        request=self.nasm.CreateAccessPointRequest(file_system_id=self.file_system_id,
            agentic_space_id=space_id,vpc_id=self.options.vpc_id,
            vsw_id=self.options.vswitch_id,enabled_ram=True,access_point_name=name,
            tag=[self.nasm.CreateAccessPointRequestTag(key='updream-managed',value='true')])
        response=await asyncio.to_thread(self.nas.create_access_point_with_options,
            request,self._runtime())
        return response.body.to_map().get('AccessPoint') or {}

    async def list_access_points(self):
        request=self.nasm.ListAccessPointsRequest(file_system_id=self.file_system_id,
            max_results=100)
        response=await asyncio.to_thread(self.nas.list_access_points_with_options,
            request,self._runtime())
        return response.body.to_map().get('AccessPoints') or []

    async def get_access_point(self,access_point_id):
        request=self.nasm.DescribeAccessPointRequest(file_system_id=self.file_system_id,
            access_point_id=access_point_id)
        response=await asyncio.to_thread(self.nas.describe_access_point_with_options,
            request,self._runtime())
        return response.body.to_map().get('AccessPoint') or {}

    async def create_volume(self,*,name,server_addr,uid,gid):
        request=self.sm.CreateVolumeRequest(body=self.sm.CreateVolumeInput(
            team_id=self.options.team_id,volume_name=name,
            agentic_fsvolume_config=self.sm.CreateVolumeInputAgenticFSVolumeConfig(
                server_addr=server_addr,user_id=uid,group_id=gid)))
        response=await asyncio.to_thread(self.sandbox.create_volume_with_options,
            request,{},self._runtime())
        body=response.body.to_map();return body.get('volume') or body.get('Volume') or {}

    async def list_volumes(self,name):
        request=self.sm.ListVolumesRequest(team_id=self.options.team_id,volume_name=name,
            max_results=100)
        response=await asyncio.to_thread(self.sandbox.list_volumes_with_options,
            request,{},self._runtime())
        body=response.body.to_map();return body.get('volumes') or body.get('Volumes') or []

    async def set_space_quota(self,*,space_id,client_token,quota_bytes,quota_files):
        request=self.nasm.SetAgenticSpaceQuotaRequest(file_system_id=self.file_system_id,
            agentic_space_id=space_id,client_token=client_token,size_limit=quota_bytes,
            file_count_limit=quota_files)
        await asyncio.to_thread(self.nas.set_agentic_space_quota_with_options,
            request,self._runtime())

    async def _maintenance_sandbox(self,operation_id,metadata,volume_mounts):
        from e2b import AsyncSandbox
        from e2b.sandbox.sandbox_api import SandboxQuery
        paginator=AsyncSandbox.list(query=SandboxQuery(metadata={
            'sandbox-harness.io/workspace-maintenance':operation_id}),**self.e2b_options)
        rows=[]
        while paginator.has_next:rows.extend(await paginator.next_items())
        if len(rows)>1:raise RuntimeError('persistent_workspace_maintenance_duplicate')
        if rows:return await AsyncSandbox.connect(rows[0].sandbox_id,**self.e2b_options)
        return await AsyncSandbox.create(template=self.options.maintenance_template_id,
            timeout=600,metadata=metadata,volume_mounts=volume_mounts,secure=True,
            network={'allow_public_traffic':False},**self.e2b_options)

    async def delete_thread_data(self,*,operation_id,mount_ref,mount_dir,thread_id):
        if not re.fullmatch(r'[0-9a-f]{64}',operation_id):
            raise ValueError('persistent_workspace_operation_identity_invalid')
        target=mount_dir.rstrip('/')+'/threads/'+thread_id
        network=json.dumps({'vpcId':self.options.vpc_id,
            'securityGroupId':self.options.security_group_id,
            'vSwitchIds':[self.options.vswitch_id]},sort_keys=True,separators=(',',':'))
        metadata={'sandbox-harness.io/workspace-maintenance':operation_id,
            'fc.sandbox.network.vpc':network,'fc.sandbox.auth.role':self.options.role_arn}
        sandbox=await self._maintenance_sandbox(operation_id,metadata,{mount_dir:mount_ref})
        try:
            script=("from pathlib import Path; import shutil; "
                f"root=Path({mount_dir!r})/'threads'; target=root/{thread_id!r}; "
                "resolved=target.resolve(strict=False); "
                "assert resolved.parent==root.resolve(); "
                "shutil.rmtree(resolved,ignore_errors=True)")
            result=await sandbox.commands.run('python3 -c '+shlex.quote(script),timeout=300)
            if result.exit_code!=0:raise RuntimeError('persistent_workspace_maintenance_failed')
        finally:await sandbox.kill()

    async def delete_volume(self,volume_id):
        request=self.sm.DeleteVolumeRequest(team_id=self.options.team_id)
        await asyncio.to_thread(self.sandbox.delete_volume_with_options,
            volume_id,request,{},self._runtime())

    async def delete_access_point(self,access_point_id):
        request=self.nasm.DeleteAccessPointRequest(file_system_id=self.file_system_id,
            access_point_id=access_point_id)
        await asyncio.to_thread(self.nas.delete_access_point_with_options,
            request,self._runtime())

    async def delete_space(self,space_id,client_token):
        request=self.nasm.DeleteAgenticSpaceRequest(file_system_id=self.file_system_id,
            agentic_space_id=space_id,client_token=client_token)
        await asyncio.to_thread(self.nas.delete_agentic_space_with_options,
            request,self._runtime())

    async def aclose(self):pass
