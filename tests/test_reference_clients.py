import json
import httpx
import pytest
from pydantic import ValidationError
from sandbox_harness.common.catalog.reference_client import (
    ReferenceClient, ReferenceQuery, ReferenceUnavailable)
from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch


@pytest.mark.parametrize('caller',['api','gateway'])
async def test_client_access_and_disable(tmp_path,caller):
    flag=tmp_path/'gate'
    cfg=ReferenceSwitch(reference_enabled=True,reference_switch_file=flag,reference_owners='owner')
    calls=[]
    async def handle(request):
        calls.append(request)
        data=json.loads(request.content)
        assert data['owner_id']=='owner' and data['thread_id']=='thread'
        assert request.headers['appid']==caller and 'sign' in request.headers
        if len(calls)==2:
            flag.write_text('off')
        return httpx.Response(200,json=dict(snapshot_id='a'*64,items=[],next_cursor=None))
    client=ReferenceClient(cfg,caller,'s'*32,transport=httpx.MockTransport(handle))
    query=ReferenceQuery(query='test')
    with pytest.raises(ValidationError):
        ReferenceQuery(query='x',owner_id='faked')
    with pytest.raises(ReferenceUnavailable):
        await client.search('owner','thread',query)
    flag.write_text('on')
    with pytest.raises(ReferenceUnavailable):
        await client.search('other','thread',query)
    assert not calls
    assert (await client.search('owner','thread',query))['items']==[]
    with pytest.raises(ReferenceUnavailable):
        await client.search('owner','thread',query)
    assert len(calls)==2


def test_no_scope_without_opt_in(tmp_path):
    flag=tmp_path/'gate'
    flag.write_text('on')
    switch=ReferenceSwitch(reference_enabled=True,reference_switch_file=flag)
    assert not switch.visible('owner')
    assert switch.routes('owner')==()
    opts=ReferenceSwitch(reference_enabled=True,reference_switch_file=flag,reference_owners='owner')
    assert opts.routes('owner')==('/v1/references/search','/v1/references/resolve','/v1/references/import','/v1/references/sources')
    assert not opts.routes('other')
    flag.write_text('off')
    assert not opts.routes('owner')


def test_browser_reference_read_owner(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from test_job_api import create_app,settings
    from unittest.mock import AsyncMock
    app=create_app(settings(tmp_path))
    with TestClient(app) as browser:
        thread=browser.post('/api/threads',json={'harness':'codex','model':'gpt-5.6',
            'reasoning_level':'standard','title':'Test'}).json()['id']
        path='/api/threads/'+thread+'/references/search'
        assert browser.post(path,json={'query':'x'}).status_code==404
        monkeypatch.setattr(ReferenceClient,'admit',lambda self,owner,account_owner: bool(owner))
        fake=AsyncMock(return_value={'items':[]})
        monkeypatch.setattr(ReferenceClient,'search',fake)
        assert browser.post(path,json={'query':'x','owner_id':'other'}).status_code==422
        assert browser.post(path,json={'query':'x'}).status_code==200
        assert fake.call_args.args[1]==thread
        detail=AsyncMock(return_value={'title':'sample'})
        monkeypatch.setattr(ReferenceClient,'resolve',detail)
        target=path.replace('/search','/resolve')
        body={'snapshot_id':'a'*64,'item_id':'b'*32,'version':1}
        assert browser.post(target,json=body).json()=={'title':'sample'}
        browser.cookies.clear()
        assert browser.post(target,json=body).status_code==404
        detail.assert_awaited_once()
        assert browser.post(path,json={'query':'x'}).status_code==404
        fake.assert_awaited_once()


async def test_gateway_reference_rechecks_after_grant(tmp_path,monkeypatch):
    from test_job_api import settings
    from sandbox_harness.services.sandbox_gateway.gateway import create_gateway
    from sandbox_harness.common.security.capability import CapabilityCodec
    from sandbox_harness.common.contracts.domain import Harness
    from unittest.mock import AsyncMock
    from starlette.requests import Request
    cfg=settings(tmp_path).model_copy(update={'redis_url':'redis://localhost:6379'})
    for harness in Harness:
        monkeypatch.setenv('SANDBOX_HARNESS_UPSTREAM_'+harness.value.upper()+'_KEY','test-key')
    app=create_gateway(cfg)
    path='/v1/references/search'
    endpoint=next(route.endpoint for route in app.routes if getattr(route,'path',None)==path)
    monkeypatch.setattr(app.state.store,'authorize_capability',AsyncMock(return_value={}))
    monkeypatch.setattr(app.state.store,'owner_id_for_thread',AsyncMock(return_value='owner'))
    mock=AsyncMock(return_value={'items':[]})
    monkeypatch.setattr(ReferenceClient,'search',mock)
    token,_=CapabilityCodec(cfg.gateway_signing_key).issue(thread_id='thread',turn_id='turn',
        sandbox_id='sandbox',harness=Harness.CODEX,model='gpt-5.6',routes=[path],
        ttl_seconds=60,max_requests=10,max_public_requests=1,token_budget=100)
    async def invoke():
        async def receive():
            return {'type':'http.request','body':b'{"query":"x"}','more_body':False}
        req=Request({'type':'http','method':'POST','path':path,'query_string':b'',
            'headers':[(b'authorization',('Bearer '+token).encode())]},receive)
        return await endpoint(req)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        await invoke()
    assert exc.value.status_code==404
    mock.assert_not_awaited()
    monkeypatch.setattr(ReferenceClient,'visible',lambda self,owner,restricted=False: bool(owner))
    assert await invoke()=={'items':[]}
    assert mock.call_args.args[:2]==('owner','thread')


async def test_detail_receipt_is_bound_to_selected_version(tmp_path):
    from sandbox_harness.common.catalog.reference_client import ReferenceSelection
    flag=tmp_path/'gate'
    flag.write_text('on')
    cfg=ReferenceSwitch(reference_enabled=True,reference_switch_file=flag,reference_owners='owner')
    selected=ReferenceSelection(snapshot_id='f'*64,item_id='a'*32,version=2)
    changed=False
    async def handle(request):
        assert request.url.path.endswith('/resolve')
        payload=selected.model_dump()
        if changed:
            payload['version']=3
        return httpx.Response(200,json=dict(**payload,title='示例',kind='blueprint',slots=[],variants=[],
            media_count=0,media=[],appearances=[],aspect='',sound=''))
    client=ReferenceClient(cfg,'api','s'*32,transport=httpx.MockTransport(handle))
    assert (await client.resolve('owner','thread',selected))['version']==2
    changed=True
    with pytest.raises(ReferenceUnavailable):
        await client.resolve('owner','thread',selected)


@pytest.mark.parametrize('headers,expected',[
    ({'X-Reference-Outcome':'incomplete'},'reference_result_incomplete'),
    ({'X-Reference-Outcome':'upstream_failed'},'reference_source_failed'),
    ({},'reference_catalog_unavailable'),
    ({'X-Reference-Outcome':'some-other-code'},'reference_catalog_unavailable')])
async def test_only_explicit_reference_failure_receipt_is_terminal(tmp_path,headers,expected):
    from sandbox_harness.common.catalog.reference_client import ResearchRequest
    flag=tmp_path/'on'
    flag.write_text('on')
    gate=ReferenceSwitch(reference_enabled=True,reference_switch_file=flag,reference_owners='owner',
        reference_search_limit=1,reference_search_backends='web')
    async def reply(request):
        return httpx.Response(502,headers=headers,content=b'ignored body')
    client=ReferenceClient(gate,'job-worker','t'*32,transport=httpx.MockTransport(reply))
    request=ResearchRequest(owner_id='owner',thread_id='t',job_id='a'*32,generation=1,request_id='c'*32,
        source='web',query='demo')
    with pytest.raises(ReferenceUnavailable,match=expected):
        await client.research(request)


def test_authenticated_browser_access_requires_a_valid_session(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from test_job_api import create_app, settings
    flag = tmp_path / "gate"
    flag.write_text("authenticated\n")
    switch = ReferenceSwitch(reference_enabled=True, reference_switch_file=flag)
    reader = ReferenceClient(switch, "api", "k"*32)
    monkeypatch.setattr(ReferenceClient, "configured", lambda name: reader)
    app = create_app(settings(tmp_path))
    with TestClient(app) as client:
        assert not client.get("/api/session").json().get("reference_catalog")
        flag.write_text("everyone")
        assert client.get("/api/session").json()["reference_catalog"]
        assert not client.get("/api/session", headers={"x-updream-ingress":"wj"}).json().get("reference_catalog")
        flag.write_text("authenticated")
        auth = client.post("/api/auth/register", json={
            "username": "rollout.account", "password": "fixture registration password"})
        assert auth.status_code == 200
        assert client.get("/api/session").json()["reference_catalog"]
        flag.write_text("on")
        assert not client.get("/api/session").json().get("reference_catalog")
        flag.write_text("authenticated")
        assert client.get("/api/session").json()["reference_catalog"]
        client.cookies.clear()
        assert not client.get("/api/session").json().get("reference_catalog")
