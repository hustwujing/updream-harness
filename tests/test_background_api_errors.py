import logging
from pathlib import Path

from fastapi.testclient import TestClient
import httpx
import pytest

from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.contracts.sandbox_contracts import (
    SandboxAuthenticationFailed, SandboxProviderUnavailable, SandboxRateLimited,
)
from sandbox_harness.services.api.app import create_app


@pytest.mark.parametrize('error,status,code',[
    (SandboxProviderUnavailable('private SDK credential detail'),503,'sandbox_provider_unavailable'),
    (SandboxRateLimited('private SDK credential detail'),503,'sandbox_rate_limited'),
    (SandboxAuthenticationFailed('private SDK credential detail'),409,'sandbox_authentication_failed'),
    (httpx.ReadTimeout('private Runtime credential detail'),502,'background_runtime_unavailable'),
])
def test_background_endpoints_bound_external_failure_and_recover(tmp_path,monkeypatch,caplog,error,status,code):
    caplog.set_level(logging.WARNING,logger='updream.events')
    root=Path(__file__).resolve().parents[1]
    app=create_app(Settings(data_root=tmp_path,
        database_url='sqlite+aiosqlite:///'+str(tmp_path/'api.db'),redis_url='',
        backend='fake',object_backend='local',model_catalog_discovery=False,
        job_catalog_path=root/'deploy/job-catalog.example.json',
        profile_catalog_path=root/'deploy/profile-catalog.example.json'))
    with TestClient(app) as client:
        broker=app.state.broker
        monkeypatch.setattr(broker,'_schedule',lambda _:None)
        thread=client.post('/api/threads',json={'harness':'codex','model':'gpt-5.6',
            'reasoning_level':'standard','title':'Background recovery'}).json()
        turn=client.post(f"/api/threads/{thread['id']}/turns",json={
            'message':'background recovery fixture','idempotency_key':'background-error-fixture'}).json()
        failure=True;calls=[]
        async def sandbox(value):
            calls.append(value.id)
            if failure:raise error from ConnectionError('private cause detail')
            return object()
        monkeypatch.setattr(broker,'_background_sandbox',sandbox)
        async def listing(_):return [{'id':'background','execution_id':'execution'}]
        async def action(_,job_id):return {'id':job_id,'status':'stopped'}
        monkeypatch.setattr(broker.runtime,'background_jobs',listing)
        monkeypatch.setattr(broker.runtime,'cancel_background_job',action)
        monkeypatch.setattr(broker.runtime,'stop_background_service',action)
        url=f"/api/turns/{turn['id']}/background-jobs"
        for method,path in [('GET',url),('POST',url+'/background/cancel'),('POST',url+'/background/stop')]:
            response=client.request(method,path)
            assert response.status_code==status
            assert response.json()['detail']==code
            assert 'private' not in response.text and 'credential' not in response.text
            assert response.headers.get('Retry-After')==('1' if status==503 else None)
            attrs=next(r.event_attributes for r in reversed(caplog.records)
                if getattr(r,'event_name',None)=='http.request.completed')
            assert attrs['updream.error_code']==code
            assert attrs['exception.type']==('ReadTimeout' if status==502 else 'ConnectionError')
            assert 'private' not in str(attrs) and 'credential' not in str(attrs)
        failure=False
        assert client.get(url).status_code==200
        assert client.post(url+'/background/cancel').json()['status']=='stopped'
        assert client.post(url+'/background/stop').json()['status']=='stopped'
        count=len(calls);client.cookies.clear()
        for method,path in [('GET',url),('POST',url+'/background/cancel'),('POST',url+'/background/stop')]:
            assert client.request(method,path).status_code==404
        assert len(calls)==count,'foreign owners must never reach the sandbox adapter'
