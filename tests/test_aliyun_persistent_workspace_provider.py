import pytest

from test_persistent_workspace import policy
from sandbox_harness.common.contracts.persistent_workspace import (
    PersistentWorkspaceProviderPending)
from sandbox_harness.services.allocation_worker.aliyun_persistent_workspace import (
    AliyunAgenticFSProvider)


class Client:
    def __init__(self):
        self.spaces=[];self.access_points=[];self.volumes=[]
        self.ap_response_lost=False;self.ap_create_calls=0;self.quota_calls=[]
    async def create_space(self,**value):
        row={'AgenticSpaceId':'space-1','FileSystemPath':value['path'],'Status':'Running'}
        self.spaces.append(row);return row
    async def list_spaces(self):return list(self.spaces)
    async def create_access_point(self,**value):
        self.ap_create_calls+=1
        row={'AccessPointId':'ap-1','AccessPointName':value['name'],
            'AgenticSpaceId':value['space_id'],'AccessPointDomain':'ap.example','Status':'active'}
        self.access_points.append(row)
        if self.ap_response_lost:raise TimeoutError('response lost')
        return row
    async def list_access_points(self):return list(self.access_points)
    async def get_access_point(self,access_point_id):
        return next(row for row in self.access_points if row['AccessPointId']==access_point_id)
    async def create_volume(self,**value):
        row={'volumeID':'volume-1','volumeName':value['name'],'status':'AVAILABLE'}
        self.volumes.append(row);return row
    async def list_volumes(self,name):return [row for row in self.volumes if row['volumeName']==name]
    async def set_space_quota(self,**value):self.quota_calls.append(value)
    async def delete_thread_data(self,**value):self.deleted=value
    async def delete_volume(self,volume_id):
        self.volumes=[row for row in self.volumes if row['volumeID']!=volume_id]
    async def delete_access_point(self,access_point_id):
        self.access_points=[row for row in self.access_points
            if row['AccessPointId']!=access_point_id]
    async def delete_space(self,space_id,client_token):
        self.spaces=[row for row in self.spaces if row['AgenticSpaceId']!=space_id]
    async def aclose(self):pass


async def run_step(provider,value,binding,operation):
    current=dict(operation)
    async def checkpoint(expected,next_phase,external):
        nonlocal current
        assert current['phase']==expected
        current={**current,'phase':next_phase,'external_state':dict(external)}
        return current
    try:return await provider.advance(value,binding,current,checkpoint),current
    except PersistentWorkspaceProviderPending:return None,current


async def test_aliyun_adapter_provisions_all_resources_behind_generic_contract(tmp_path):
    value=policy(tmp_path);client=Client();provider=AliyunAgenticFSProvider(client)
    binding={'id':'a'*64,'quota_bytes':10*1024**3,'quota_files':100000}
    operation={'phase':'START','external_state':{}}
    result=None
    for _ in range(10):
        result,operation=await run_step(provider,value,binding,operation)
        if result:break
    assert result and result.mount_ref.startswith('updream-user-volume-')
    assert result.external_state['space_id']=='space-1'
    assert result.external_state['access_point_id']=='ap-1'
    assert result.external_state['volume_id']=='volume-1'
    assert client.ap_create_calls==1


async def test_lost_access_point_response_reconciles_name_without_duplicate_create(tmp_path):
    value=policy(tmp_path);client=Client();client.ap_response_lost=True
    provider=AliyunAgenticFSProvider(client)
    binding={'id':'b'*64,'quota_bytes':10*1024**3,'quota_files':100000}
    operation={'phase':'START','external_state':{}}
    for _ in range(2):_,operation=await run_step(provider,value,binding,operation)
    assert operation['phase']=='ACCESS_POINT_SENDING' and client.ap_create_calls==1
    client.ap_response_lost=False
    result=None
    for _ in range(6):
        result,operation=await run_step(provider,value,binding,operation)
        if result:break
    assert result and client.ap_create_calls==1


async def test_aliyun_expand_uses_idempotent_operation_identity(tmp_path):
    value=policy(tmp_path);client=Client();provider=AliyunAgenticFSProvider(client)
    binding={'id':'c'*64,'mount_ref':'volume','external_state':{'space_id':'space-1'}}
    operation={'id':'d'*64,'phase':'START','external_state':{},
        'request':{'target_bytes':20*1024**3,'target_files':100000}}
    async def checkpoint(expected,next_phase,external):
        nonlocal operation
        assert operation['phase']==expected
        operation={**operation,'phase':next_phase,'external_state':dict(external)}
        return operation
    result=await provider.expand(value,binding,operation,checkpoint)
    assert result and operation['phase']=='QUOTA_ACCEPTED'
    assert client.quota_calls==[{'space_id':'space-1','client_token':'d'*64,
        'quota_bytes':20*1024**3,'quota_files':100000}]


async def test_aliyun_gc_deletes_only_frozen_thread_directory(tmp_path):
    value=policy(tmp_path);client=Client();provider=AliyunAgenticFSProvider(client)
    binding={'id':'c'*64,'mount_ref':'volume','external_state':{'space_id':'space-1'}}
    operation={'id':'e'*64,'phase':'START','external_state':{},
        'request':{'action':'delete_thread','thread_id':'t'*32}}
    async def checkpoint(expected,next_phase,external):
        nonlocal operation
        assert operation['phase']==expected
        operation={**operation,'phase':next_phase,'external_state':dict(external)}
        return operation
    result=await provider.gc(value,binding,operation,checkpoint)
    assert result.mount_ref=='volume' and operation['phase']=='DELETE_ACCEPTED'
    assert client.deleted=={'operation_id':'e'*64,'mount_ref':'volume',
        'mount_dir':'/mnt/updream','thread_id':'t'*32}


async def test_aliyun_delete_confirms_each_provider_resource_absent_in_reverse_order(tmp_path):
    value=policy(tmp_path);client=Client();provider=AliyunAgenticFSProvider(client)
    client.spaces=[{'AgenticSpaceId':'space-1','FileSystemPath':'/u/','Status':'Running'}]
    client.access_points=[{'AccessPointId':'ap-1','AgenticSpaceId':'space-1'}]
    client.volumes=[{'volumeID':'volume-1','volumeName':'volume','status':'AVAILABLE'}]
    binding={'id':'c'*64,'mount_ref':'volume','external_state':{
        'space_id':'space-1','access_point_id':'ap-1','volume_id':'volume-1',
        'volume_name':'volume'}}
    operation={'id':'f'*64,'phase':'START','external_state':{},'request':{}}
    async def checkpoint(expected,next_phase,external):
        nonlocal operation
        assert operation['phase']==expected
        operation={**operation,'phase':next_phase,'external_state':dict(external)}
        return operation
    result=None
    for _ in range(8):
        try:result=await provider.delete(value,binding,operation,checkpoint)
        except PersistentWorkspaceProviderPending:continue
        if result:break
    assert result and operation['phase']=='DELETE_ACCEPTED'
    assert client.volumes==client.access_points==client.spaces==[]
