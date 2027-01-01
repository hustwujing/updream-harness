import asyncio
import base64
import json
import struct

import pytest
from starlette.requests import Request

from sandbox_harness.common.security.capability import (CapabilityCodec)
from sandbox_harness.common.configuration.config import (Settings)
from sandbox_harness.common.contracts.domain import (Harness)
from sandbox_harness.services.sandbox_gateway.gateway import (bounded_request_body, enforce_model_output_budget, estimate_model_input_tokens, model_endpoint_kind, model_token_reservation)
from test_support.legacy_store import (Store)


@pytest.fixture(autouse=True)
def configured_model_credentials(monkeypatch):
    for harness in Harness:
        monkeypatch.setenv('SANDBOX_HARNESS_UPSTREAM_'+harness.value.upper()+'_KEY','test-key')


def claims(settings, *, nonce="", token_budget=10, max_requests=3, parent_nonce="",
           parent_token_budget=0):
    _, value = CapabilityCodec(settings.gateway_signing_key).issue(
        thread_id="thread", turn_id="turn", sandbox_id="sandbox", harness=Harness.CODEX,
        model="gpt-5.6", routes=["/v1/models/codex"], ttl_seconds=3600,
        max_requests=max_requests, max_public_requests=2, token_budget=token_budget,
        parent_nonce=parent_nonce, parent_token_budget=parent_token_budget)
    return value.model_copy(update={"nonce":nonce}) if nonce else value


@pytest.mark.parametrize(("suffix","field"), [
    ("/responses","max_output_tokens"),
    ("/messages","max_tokens"),
    ("/chat/completions","max_tokens"),
])
def test_native_model_protocols_enforce_output_budget(suffix,field):
    with pytest.raises(Exception) as captured:
        enforce_model_output_budget({field:100_000},suffix,1)
    assert captured.value.status_code==400
    payload={};assert enforce_model_output_budget(payload,suffix,7)==7
    assert payload[field]==7


def test_model_input_estimate_counts_inline_images_by_dimensions_not_base64_bytes():
    png=(b'\x89PNG\r\n\x1a\n'+b'\x00\x00\x00\rIHDR'+struct.pack('>II',972,896)+
        b'\x08\x06\x00\x00\x00'+b'x'*(1450*1024))
    uri='data:image/png;base64,'+base64.b64encode(png).decode()
    payload={'input':[{'role':'user','content':[{'type':'input_text','text':'检查这张图'},
        {'type':'input_image','image_url':uri}]}]}
    raw=json.dumps(payload,separators=(',',':')).encode()
    estimate=estimate_model_input_tokens(payload,len(raw))
    assert len(raw)>1_900_000
    assert 4_000<estimate<20_000
    assert enforce_model_output_budget(payload,'/responses',100_000,estimate)==8192


def test_output_budget_does_not_precharge_unknown_cache_outcome():
    payload={'max_output_tokens':20}
    assert enforce_model_output_budget(payload,'/responses',100,95)==20


def test_model_reservation_bounds_input_and_output_without_locking_remaining_budget():
    payload={'max_output_tokens':20}
    assert model_token_reservation(payload,'/responses','generation',100,50)==70
    with pytest.raises(Exception) as captured:
        model_token_reservation(payload,'/responses','generation',60,50)
    assert captured.value.status_code==400


@pytest.mark.parametrize("suffix,field", [("/messages","max_tokens"),("/responses","max_output_tokens")])
def test_budget_retries_only_if_other_reservations_can_free_enough(suffix,field):
    for remaining,unspent,status,code in [
        (300562,300562,400,"model_token_budget_exhausted"),
        (300562,503686,400,"model_token_budget_exhausted"),
        (300562,503687,429,"model_token_budget_busy"),
    ]:
        with pytest.raises(Exception) as exc:
            model_token_reservation({field:3687},suffix,"generation",remaining,500000,unspent=unspent)
        assert (exc.value.status_code,exc.value.detail)==(status,code)
    assert model_token_reservation({field:3687},suffix,"generation",503687,500000)==503687
    payload={}
    assert model_token_reservation(payload,suffix,"generation",12,10,unspent=100)==12
    assert payload[field]==2


def test_model_input_estimate_is_conservative_for_text_and_malformed_binary():
    text={'input':'中'*3000+'x'*3000};raw=json.dumps(text,ensure_ascii=False).encode()
    estimate=estimate_model_input_tokens(text,len(raw))
    assert 3000<=estimate<=len(raw)
    malformed={'input':[{'type':'input_image','image_url':'data:image/png;base64,***'}]}
    malformed_size=len(json.dumps(malformed).encode())
    assert estimate_model_input_tokens(malformed,malformed_size)==malformed_size


@pytest.mark.parametrize(("harness","suffix","kind"),[
    (Harness.CODEX,"/responses","generation"),
    (Harness.CODEX,"/responses/compact","compaction"),
    (Harness.CLAUDE,"/messages","generation"),
    (Harness.CLAUDE,"/messages/count_tokens","token_count"),
    (Harness.DEEPSEEK,"/messages","generation"),
    (Harness.DEEPSEEK,"/messages/count_tokens","token_count"),
])
def test_native_model_endpoint_policy_is_explicit_per_harness(harness,suffix,kind):
    assert model_endpoint_kind(harness,suffix)==kind


@pytest.mark.parametrize(("harness","suffix"),[
    (Harness.CODEX,"/messages"),
    (Harness.CLAUDE,"/responses/compact"),
    (Harness.DEEPSEEK,"/responses"),
    (Harness.DEEPSEEK,"/chat/completions"),
    (Harness.CLAUDE,"/messages/batches"),
])
def test_native_model_endpoint_policy_rejects_cross_protocol_and_unneeded_routes(harness,suffix):
    assert model_endpoint_kind(harness,suffix) is None


@pytest.mark.parametrize("enabled",[False,True])
async def test_native_auxiliary_model_routes_preserve_payload_and_budget_semantics(tmp_path,monkeypatch,enabled):
    import httpx
    import sandbox_harness.services.sandbox_gateway.gateway as gateway
    from sandbox_harness.common.models.model_activity import (OutputProbe)
    class Redis:pass
    class SecurityStore:
        def __init__(self,*args,**kwargs):self.reservations=[];self.finalized=[]
        async def authorize_capability(self,claims,usage="request"):
            return {"request_count":1,"public_request_count":0,"token_remaining":100_000}
        async def reserve_model_tokens(self,claims,request_id,requested_output):
            self.reservations.append((request_id,requested_output))
            return {"reserved":100_000,"remaining":100_000-requested_output}
        async def finalize_model_tokens(self,request_id,usage):
            self.finalized.append((request_id,usage));return {"charged":usage or 100_000}
    store=SecurityStore();requests=[];activities=[];reservations=[]
    def record_event(name, **fields):
        if name == 'model.budget.reserved':
            reservations.append(fields)
    monkeypatch.setattr(gateway,"event",record_event)
    monkeypatch.setattr(gateway.Redis,"from_url",lambda *args,**kwargs:Redis())
    monkeypatch.setattr(gateway,"gateway_repositories",lambda *args,**kwargs:store)
    class Activity:
        def __init__(self,*args):
            self.request_id="request-"+str(len(activities));self.probe=OutputProbe();self.finished=False
            self.header_ms=None;self.span=None;activities.append(self)
        async def start(self):pass
        async def observe(self,data):self.probe.feed(data)
        async def finish(self,*args,**kwargs):self.probe.finish();self.finished=True
    monkeypatch.setattr(gateway,"ModelActivity",Activity)
    async def respond(_client,request,*args):
        requests.append(request)
        body=(b'{"input_tokens":321}' if request.url.path.endswith("count_tokens") else
            b'{"output":[],"usage":{"input_tokens":12,"output_tokens":3,"input_tokens_details":{"cached_tokens":10}}}')
        return httpx.Response(200,headers={"content-type":"application/json"},content=body)
    monkeypatch.setattr(gateway,"send_with_start_timeout",respond)
    settings=Settings(backend="fake",data_root=tmp_path,
        database_url="sqlite+aiosqlite:///"+str(tmp_path/"native-routes.db"),
        model_input_calibration_routes=["codex/selected-model","claude/selected-model"] if enabled else [],
        model_default_output_tokens={"codex/selected-model":16384,"codex/ignored":16385},
        upstream_codex="http://codex",upstream_claude="http://claude")
    app=gateway.create_gateway(settings)
    endpoint=next(route.endpoint for route in app.routes if getattr(route,"path",None)=="/{path:path}")

    grants={}
    async def invoke(harness,suffix,payload,query=b""):
        token,_=CapabilityCodec(settings.gateway_signing_key).issue(thread_id="thread",turn_id="turn",
            sandbox_id="sandbox",harness=harness,model="selected-model",
            routes=["/v1/models/"+harness.value],ttl_seconds=60,max_requests=10,
            max_public_requests=1,token_budget=100_000)
        token=grants.setdefault(harness,token)
        body=json.dumps(payload).encode();sent=False
        async def receive():
            nonlocal sent
            if sent:return {"type":"http.request","body":b"","more_body":False}
            sent=True;return {"type":"http.request","body":body,"more_body":False}
        path=f"/v1/models/{harness.value}{suffix}"
        request=Request({"type":"http","method":"POST","path":path,"query_string":query,
            "headers":[(b"authorization",("Bearer "+token).encode())]},receive)
        response=await endpoint(path.removeprefix("/"),request)
        if response.status_code == 400:
            return response
        received=b"".join([chunk async for chunk in response.body_iterator])
        return json.loads(received)

    counted=await invoke(Harness.CLAUDE,"/messages/count_tokens",
        {"model":"ignored","messages":[{"role":"user","content":"hello"}]},b"beta=true")
    assert counted=={"input_tokens":321}
    assert requests[0].url.path=="/messages/count_tokens" and requests[0].url.query==b"beta=true"
    assert json.loads(requests[0].content)["model"]=="selected-model"
    assert store.reservations==[] and activities==[]

    compacted=await invoke(Harness.CODEX,"/responses/compact",
        {"model":"ignored","input":[{"role":"user","content":"keep this"}]})
    assert compacted["usage"]=={"input_tokens":12,"output_tokens":3,
        "input_tokens_details":{"cached_tokens":10}}
    compact_body=json.loads(requests[1].content)
    assert compact_body["model"]=="selected-model" and compact_body["input"][0]["content"]=="keep this"
    assert "max_output_tokens" not in compact_body
    assert len(store.reservations)==1 and len(activities)==1
    assert len(reservations)==1
    fields=reservations[0]
    assert fields['estimated_input_tokens']+fields['reserved_output_tokens']==fields['reserved_tokens']
    assert fields['reserved_tokens']==store.reservations[0][1]
    assert set(fields)=={'estimated_input_tokens','reserved_output_tokens','reserved_tokens',
                         'full_input_estimate','calibrated_input_estimate','prefix_matched','calibration_applied',
                         'turn_id','model_request_id','reason','operation','context_meter_valid',
                         'tool_output_estimate','instruction_estimate','tool_schema_estimate',
                         'conversation_estimate','visual_input_estimate'}
    assert fields['operation']=='compaction' and fields['context_meter_valid']
    assert fields['conversation_estimate']>0 and 'keep this' not in str(fields)
    assert all(type(v) is int for k,v in fields.items() if k.endswith('_estimate'))
    assert store.finalized==[("request-0",6)]
    history=[{"role":"user","content":"synthetic "*500}]
    await invoke(Harness.CODEX,"/responses",{"input":history})
    history.append({"role":"assistant","content":"reply"})
    await invoke(Harness.CODEX,"/responses",{"input":history})
    assert not reservations[-2]["prefix_matched"]
    assert reservations[-1]["prefix_matched"]
    assert reservations[-1]["calibration_applied"] is enabled
    selected="calibrated_input_estimate" if enabled else "full_input_estimate"
    assert store.reservations[-1][1]==reservations[-1][selected]+16384
    assert json.loads(requests[-1].content)['max_output_tokens']==16384
    assert reservations[-1]["calibrated_input_estimate"] < reservations[-1]["full_input_estimate"]
    await invoke(Harness.CODEX,"/responses/compact",{"input":history})
    history.append({"role":"user","content":"next"})
    await invoke(Harness.CODEX,"/responses",{"input":history})
    assert not reservations[-1]["prefix_matched"]
    assert len(requests)==6
    await invoke(Harness.CLAUDE,"/messages",{"messages":[]})
    assert json.loads(requests[-1].content)["max_tokens"]==8192
    await invoke(Harness.CODEX,"/responses",{"input":[],"max_output_tokens":256})
    assert json.loads(requests[-1].content)["max_output_tokens"]==256
    assert reservations[-1]["reserved_output_tokens"]==256

    marker = {"cache_control": {"type": "ephemeral"}}
    block = {"type": "text", "text": "synthetic " * 500}
    await invoke(Harness.CLAUDE, "/messages",
                 {"messages": [{"role": "user", "content": [{**block, **marker}]}]})
    await invoke(Harness.CLAUDE, "/messages", {"messages": [
        {"role": "user", "content": [block]},
        {"role": "assistant", "content": [{"type": "text", "text": "ok", **marker}]}]})
    assert reservations[-1]["prefix_matched"]
    assert reservations[-1]["calibration_applied"] is enabled
    assert reservations[-1]["calibrated_input_estimate"] >= 512 + 13
    assert store.finalized[-1][1] == 6
    assert json.loads(requests[-1].content)["messages"][-1]["content"][0]["cache_control"] == marker["cache_control"]
    rejected = await invoke(Harness.CLAUDE, "/messages", {"messages": [], "max_tokens": 100001})
    assert rejected.status_code == 400 and rejected.headers["x-should-retry"] == "false"
    assert json.loads(rejected.body)["error"] == {
        "type": "billing_error", "message": "model_token_budget_exhausted"}
    assert len(requests) == 10


@pytest.mark.parametrize("code,status", [("model_token_budget_exhausted",400),("model_token_budget_busy",429)])
async def test_local_budget_rejection_terminalizes_model_activity_before_upstream(tmp_path,monkeypatch,code,status):
    import sandbox_harness.services.sandbox_gateway.gateway as gateway
    class Redis:pass
    class SecurityStore:
        async def authorize_capability(self,*args,**kwargs):
            return {'request_count':1,'public_request_count':0,'token_remaining':100_000}
        async def reserve_model_tokens(self,*args,**kwargs):
            raise ValueError(code)
    store=SecurityStore();activities=[]
    monkeypatch.setattr(gateway.Redis,'from_url',lambda *args,**kwargs:Redis())
    monkeypatch.setattr(gateway,'gateway_repositories',lambda *args,**kwargs:store)
    class Activity:
        def __init__(self,*args):
            self.request_id='local-budget';self.started=False;self.finished=[];activities.append(self)
        async def start(self):self.started=True
        async def finish(self,*args,**kwargs):self.finished.append((args,kwargs))
    monkeypatch.setattr(gateway,'ModelActivity',Activity)
    settings=Settings(backend='fake',data_root=tmp_path,
        database_url='sqlite+aiosqlite:///'+str(tmp_path/'local-budget.db'),upstream_codex='http://unused')
    app=gateway.create_gateway(settings)
    token,_=CapabilityCodec(settings.gateway_signing_key).issue(thread_id='thread',turn_id='turn',
        sandbox_id='sandbox',harness=Harness.CODEX,model='gpt-5.6',routes=['/v1/models/codex'],
        ttl_seconds=60,max_requests=10,max_public_requests=1,token_budget=100_000)
    body=b'{"model":"ignored","input":"hello"}';sent=False
    async def receive():
        nonlocal sent
        if sent:return {'type':'http.request','body':b'','more_body':False}
        sent=True;return {'type':'http.request','body':body,'more_body':False}
    request=Request({'type':'http','method':'POST','path':'/v1/models/codex/responses',
        'query_string':b'','headers':[(b'authorization',('Bearer '+token).encode())]},receive)
    endpoint=next(route.endpoint for route in app.routes if getattr(route,'path',None)=='/{path:path}')
    with pytest.raises(Exception) as raised:await endpoint('v1/models/codex/responses',request)
    assert raised.value.status_code==status and raised.value.detail==code
    assert activities[0].started
    assert activities[0].finished==[((status,),{'error_code':code})]


async def test_durable_capability_counts_revocation_and_token_reservations_survive_restart(tmp_path):
    settings=Settings(backend="fake",data_root=tmp_path,
        database_url="sqlite+aiosqlite:///"+str(tmp_path/"capabilities.db"))
    value=claims(settings,token_budget=10,max_requests=1)
    store=Store(settings.database_url);await store.initialize()
    assert (await store.authorize_capability(value,"request"))["request_count"]==1
    first=await store.reserve_model_tokens(value,"request-one",6)
    assert first["reserved"]==6
    with pytest.raises(ValueError,match="model_token_budget_busy"):
        await store.reserve_model_tokens(value,"request-two",5)
    assert (await store.finalize_model_tokens("request-one",4))["charged"]==4
    assert (await store.finalize_model_tokens("request-one",9))=={"charged":4,"reused":True}
    second=await store.reserve_model_tokens(value,"request-two",6)
    assert second["reserved"]==6
    assert (await store.finalize_model_tokens("request-two",None))["charged"]==6
    await store.revoke_capability(value.nonce,value.expires_at);await store.close()

    restarted=Store(settings.database_url);await restarted.initialize()
    try:
        with pytest.raises(ValueError,match="capability_revoked"):
            await restarted.authorize_capability(value,"check")
        with pytest.raises(ValueError,match="capability_revoked"):
            await restarted.authorize_capability(value,"request")
    finally:await restarted.close()


async def test_request_limit_survives_gateway_store_restart_without_redis(tmp_path):
    settings=Settings(backend="fake",data_root=tmp_path,
        database_url="sqlite+aiosqlite:///"+str(tmp_path/"request-count.db"))
    value=claims(settings,max_requests=1)
    public=claims(settings,max_requests=5)
    first=Store(settings.database_url);await first.initialize()
    await first.authorize_capability(value,"request")
    await first.authorize_capability(public,"public");await first.authorize_capability(public,"public")
    await first.close()
    restarted=Store(settings.database_url);await restarted.initialize()
    try:
        with pytest.raises(ValueError,match="capability_request_limit"):
            await restarted.authorize_capability(value,"request")
        with pytest.raises(ValueError,match="capability_public_request_limit"):
            await restarted.authorize_capability(public,"public")
    finally:await restarted.close()


async def test_gateway_revocation_survives_redis_reset(tmp_path,monkeypatch):
    import sandbox_harness.services.sandbox_gateway.gateway as gateway
    settings=Settings(backend="fake",data_root=tmp_path,
        database_url="sqlite+aiosqlite:///"+str(tmp_path/"redis-reset.db"))
    store=Store(settings.database_url);await store.initialize()
    class Redis:
        def __init__(self):self.values={}
        async def set(self,key,value,**kwargs):self.values[key]=value
    redis=Redis()
    monkeypatch.setattr(gateway.Redis,"from_url",lambda *args,**kwargs:redis)
    monkeypatch.setattr(gateway,"gateway_repositories",lambda *args,**kwargs:store)
    app=gateway.create_gateway(settings)
    token,value=CapabilityCodec(settings.gateway_signing_key).issue(thread_id="thread",turn_id="turn",
        sandbox_id="sandbox",harness=Harness.CODEX,model="gpt-5.6",
        routes=["/v1/not-configured"],ttl_seconds=60,max_requests=5,
        max_public_requests=2,token_budget=10)
    proxy=next(route.endpoint for route in app.routes if getattr(route,"path",None)=="/{path:path}")
    def request(path,extra=()):return Request({"type":"http","method":"GET","path":path,
        "query_string":b"","headers":[(b"authorization",("Bearer "+token).encode()),*extra]})
    try:
        with pytest.raises(Exception) as before:
            await proxy("v1/not-configured",request("/v1/not-configured"))
        assert before.value.status_code==404
        revoke=next(route.endpoint for route in app.routes
            if getattr(route,"path",None)=="/internal/revoke/{nonce}")
        await revoke(value.nonce,request("/internal/revoke/"+value.nonce,
            ((b"x-sandbox-harness-control",settings.gateway_control_key.encode()),)))
        redis.values.clear()
        with pytest.raises(Exception) as after:
            await proxy("v1/not-configured",request("/v1/not-configured"))
        assert after.value.status_code==401 and after.value.detail=="capability_revoked"
    finally:await store.close()


async def test_gateway_fails_closed_when_capability_authority_is_unavailable(tmp_path,monkeypatch):
    import sandbox_harness.services.sandbox_gateway.gateway as gateway
    class Redis:pass
    class BrokenStore:
        def __init__(self,*args,**kwargs):pass
        async def authorize_capability(self,*args,**kwargs):raise RuntimeError("database unavailable")
    monkeypatch.setattr(gateway.Redis,"from_url",lambda *args,**kwargs:Redis())
    monkeypatch.setattr(gateway,"gateway_repositories",BrokenStore)
    settings=Settings(backend="fake",data_root=tmp_path,
        database_url="sqlite+aiosqlite:///"+str(tmp_path/"authority-down.db"))
    app=gateway.create_gateway(settings)
    token,_=CapabilityCodec(settings.gateway_signing_key).issue(thread_id="thread",turn_id="turn",
        sandbox_id="sandbox",harness=Harness.CODEX,model="gpt-5.6",routes=["/v1/down"],
        ttl_seconds=60,max_requests=2,max_public_requests=1,token_budget=10)
    request=Request({"type":"http","method":"GET","path":"/v1/down","query_string":b"",
        "headers":[(b"authorization",("Bearer "+token).encode())]})
    endpoint=next(route.endpoint for route in app.routes if getattr(route,"path",None)=="/{path:path}")
    with pytest.raises(Exception) as captured:await endpoint("v1/down",request)
    assert captured.value.status_code==503
    assert captured.value.detail=="capability_authority_unavailable"


async def test_child_grants_share_parent_token_budget(tmp_path):
    settings=Settings(backend="fake",data_root=tmp_path,
        database_url="sqlite+aiosqlite:///"+str(tmp_path/"parent-budget.db"))
    store=Store(settings.database_url);await store.initialize()
    try:
        first=claims(settings,nonce="child-one",token_budget=8,
            parent_nonce="parent",parent_token_budget=10)
        second=claims(settings,nonce="child-two",token_budget=8,
            parent_nonce="parent",parent_token_budget=10)
        await store.authorize_capability(first,"check");await store.authorize_capability(second,"check")
        assert (await store.reserve_model_tokens(first,"child-request-one",8))["reserved"]==8
        budget = await store.authorize_capability(second, "check")
        assert budget["token_remaining"] == 2 and budget["token_unspent"] == 8
        with pytest.raises(ValueError,match="model_token_budget_busy"):
            await store.reserve_model_tokens(second,"child-request-two",3)
        await store.finalize_model_tokens("child-request-one",4)
        with pytest.raises(ValueError,match="model_token_budget_exhausted"):
            await store.reserve_model_tokens(second,"child-request-large",7)
        assert (await store.reserve_model_tokens(second,"child-request-two",3))["reserved"]==3
    finally:await store.close()


async def test_capability_revoke_releases_orphaned_model_reservation(tmp_path):
    from sqlalchemy import select
    from test_support.legacy_store import (CapabilityLedgerRow,ModelTokenReservationRow)
    settings=Settings(backend='fake',data_root=tmp_path,
        database_url='sqlite+aiosqlite:///'+str(tmp_path/'orphan-reservation.db'))
    value=claims(settings,token_budget=100,parent_nonce='parent-budget',
        parent_token_budget=100);store=Store(settings.database_url);await store.initialize()
    try:
        assert (await store.reserve_model_tokens(value,'orphan-request',40))['reserved']==40
        await store.revoke_capability(value.nonce,value.expires_at)
        async with store.connections() as db:
            ledger=await db.get(CapabilityLedgerRow,value.nonce)
            parent=await db.get(CapabilityLedgerRow,value.parent_nonce)
            reservation=await db.get(ModelTokenReservationRow,'orphan-request')
        assert ledger.revoked and ledger.token_reserved==0 and ledger.token_consumed==0
        assert parent.token_reserved==0 and parent.token_consumed==0
        assert reservation.state=='released' and reservation.charged==0
    finally:await store.close()


async def test_concurrent_durable_request_counter_has_one_winner(tmp_path):
    settings=Settings(backend="fake",data_root=tmp_path,
        database_url="sqlite+aiosqlite:///"+str(tmp_path/"request-race.db"))
    value=claims(settings,max_requests=1);stores=[Store(settings.database_url) for _ in range(8)]
    await stores[0].initialize();await stores[0].authorize_capability(value,"check")
    try:
        results=await asyncio.gather(*(store.authorize_capability(value,"request")
            for store in stores),return_exceptions=True)
        assert sum(isinstance(item,dict) for item in results)==1
        assert sum(isinstance(item,ValueError) and str(item)=="capability_request_limit"
            for item in results)==7
    finally:await asyncio.gather(*(store.close() for store in stores))


def test_output_probe_reads_non_stream_and_three_native_usage_shapes():
    from sandbox_harness.common.models.model_activity import (OutputProbe)
    rows=[
        b'data: {"type":"response.completed","response":{"usage":{"input_tokens":3,"output_tokens":4}}}\n\n',
        b'data: {"type":"message_start","message":{"usage":{"input_tokens":5}}}\n\n'
        b'data: {"type":"message_delta","usage":{"output_tokens":6}}\n\n',
        b'{"choices":[{"message":{"content":"ok"}}],"usage":{"prompt_tokens":7,"completion_tokens":8}}',
    ]
    expected=[(3,4),(5,6),(7,8)]
    for raw,pair in zip(rows,expected):
        probe=OutputProbe();probe.feed(raw);probe.finish()
        assert (probe.input_tokens,probe.output_tokens)==pair


async def test_gateway_request_body_limits_declared_chunked_and_stalled_inputs():
    calls=0
    async def unread():
        nonlocal calls;calls+=1
        return {"type":"http.request","body":b"ignored","more_body":False}
    declared=Request({"type":"http","method":"POST","path":"/","query_string":b"",
        "headers":[(b"content-length",b"100")]},unread)
    with pytest.raises(Exception) as captured:
        await bounded_request_body(declared,8,.1,1)
    assert captured.value.status_code==413 and calls==0

    chunks=[b"1234",b"56789",b"unread"];position=0
    async def overflow():
        nonlocal position
        value=chunks[position];position+=1
        return {"type":"http.request","body":value,"more_body":position<len(chunks)}
    chunked=Request({"type":"http","method":"POST","path":"/","query_string":b"",
        "headers":[]},overflow)
    with pytest.raises(Exception) as captured:
        await bounded_request_body(chunked,8,.1,1)
    assert captured.value.status_code==413 and position==2

    first=True
    async def stalled():
        nonlocal first
        if first:first=False;return {"type":"http.request","body":b"x","more_body":True}
        await asyncio.Event().wait()
    slow=Request({"type":"http","method":"POST","path":"/","query_string":b"",
        "headers":[]},stalled)
    with pytest.raises(Exception) as captured:
        await bounded_request_body(slow,8,.01,.1)
    assert captured.value.status_code==408 and captured.value.detail=="request_body_timeout"


@pytest.mark.parametrize(("name","harness","suffix","field"),[
    ("codex",Harness.CODEX,"responses","max_output_tokens"),
    ("claude",Harness.CLAUDE,"messages","max_tokens"),
    ("deepseek",Harness.DEEPSEEK,"messages","max_tokens"),
])
async def test_excessive_native_model_request_never_reaches_upstream(
        tmp_path,monkeypatch,name,harness,suffix,field):
    import sandbox_harness.services.sandbox_gateway.gateway as gateway
    class Redis:
        pass
    class SecurityStore:
        def __init__(self,*args,**kwargs):pass
        async def authorize_capability(self,claims,usage="request"):
            return {"request_count":1,"public_request_count":0,"token_remaining":1}
        async def persist_runtime_event(self,*args,**kwargs):return None
    monkeypatch.setattr(gateway.Redis,"from_url",lambda *args,**kwargs:Redis())
    monkeypatch.setattr(gateway,"gateway_repositories",SecurityStore)
    calls=[]
    async def forwarded(*args,**kwargs):calls.append(True)
    monkeypatch.setattr(gateway,"send_with_start_timeout",forwarded)
    settings=Settings(backend="fake",data_root=tmp_path,
        database_url="sqlite+aiosqlite:///"+str(tmp_path/(name+".db")),
        **{"upstream_"+name:"http://upstream"})
    app=gateway.create_gateway(settings)
    token,_=CapabilityCodec(settings.gateway_signing_key).issue(thread_id="thread",turn_id="turn",
        sandbox_id="sandbox",harness=harness,model="test-model",routes=["/v1/models/"+name],
        ttl_seconds=60,max_requests=2,max_public_requests=1,token_budget=1)
    body=json.dumps({field:100_000,"stream":True}).encode();sent=False
    async def receive():
        nonlocal sent
        if sent:return {"type":"http.request","body":b"","more_body":False}
        sent=True;return {"type":"http.request","body":body,"more_body":False}
    request=Request({"type":"http","method":"POST",
        "path":f"/v1/models/{name}/{suffix}","query_string":b"",
        "headers":[(b"authorization",("Bearer "+token).encode())]},receive)
    endpoint=next(route.endpoint for route in app.routes if getattr(route,"path",None)=="/{path:path}")
    if harness == Harness.CLAUDE:
        rejected = await endpoint(f"v1/models/{name}/{suffix}", request)
        assert json.loads(rejected.body)["detail"] == "model_token_budget_exhausted"
    else:
        with pytest.raises(gateway.HTTPException) as captured:
            await endpoint(f"v1/models/{name}/{suffix}", request)
        rejected = captured.value
    assert rejected.status_code == 400 and calls == []


async def model_gateway_fixture(tmp_path,monkeypatch,stream,content_type, *, total=1200, idle=.01):
    import httpx
    import sandbox_harness.services.sandbox_gateway.gateway as gateway
    from sandbox_harness.common.models.model_activity import (OutputProbe)
    class Redis:pass
    class SecurityStore:
        def __init__(self,*args,**kwargs):self.finalized=[]
        async def authorize_capability(self,claims,usage="request"):
            return {"request_count":1,"public_request_count":0,"token_remaining":100}
        async def reserve_model_tokens(self,claims,request_id,requested_output):
            return {"reserved":100,"remaining":90}
        async def finalize_model_tokens(self,request_id,usage):
            self.finalized.append((request_id,usage));return {"charged":usage or 100}
    store=SecurityStore()
    monkeypatch.setattr(gateway.Redis,"from_url",lambda *args,**kwargs:Redis())
    monkeypatch.setattr(gateway,"gateway_repositories",lambda *args,**kwargs:store)
    class Activity:
        def __init__(self,*args):self.request_id="idle-request";self.probe=OutputProbe();self.finished=False
        async def start(self):pass
        async def observe(self,data):self.probe.feed(data)
        async def finish(self,*args,**kwargs):
            if not self.finished:self.probe.finish();self.finished=True
    monkeypatch.setattr(gateway,"ModelActivity",Activity)
    async def respond(*args):return httpx.Response(200,headers={"content-type":content_type},stream=stream)
    monkeypatch.setattr(gateway,"send_with_start_timeout",respond)
    settings=Settings(backend="fake",data_root=tmp_path,
        database_url="sqlite+aiosqlite:///"+str(tmp_path/"idle.db"),
        upstream_codex="http://upstream").model_copy(update={"gateway_model_idle_timeout_seconds":idle,"gateway_model_total_timeout_seconds":total})
    app=gateway.create_gateway(settings)
    token,_=CapabilityCodec(settings.gateway_signing_key).issue(thread_id="thread",turn_id="turn",
        sandbox_id="sandbox",harness=Harness.CODEX,model="gpt-5.6",routes=["/v1/models/codex"],
        ttl_seconds=60,max_requests=2,max_public_requests=1,token_budget=100)
    body=b'{"max_output_tokens":10,"stream":true}';sent=False
    async def receive():
        nonlocal sent
        if sent:return {"type":"http.request","body":b"","more_body":False}
        sent=True;return {"type":"http.request","body":body,"more_body":False}
    request=Request({"type":"http","method":"POST","path":"/v1/models/codex/responses",
        "query_string":b"","headers":[(b"authorization",("Bearer "+token).encode())]},receive)
    endpoint=next(route.endpoint for route in app.routes if getattr(route,"path",None)=="/{path:path}")
    return endpoint,request,store


@pytest.mark.parametrize("content_type",["text/event-stream","application/json"])
async def test_model_idle_before_first_byte_is_504(tmp_path,monkeypatch,content_type):
    import httpx
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.Event().wait()
            yield b"never"
    endpoint,request,store=await model_gateway_fixture(tmp_path,monkeypatch,Stream(),content_type)
    with pytest.raises(Exception) as captured:
        await endpoint("v1/models/codex/responses",request)
    assert captured.value.status_code==504
    assert captured.value.detail=="model_response_idle_timeout"
    assert store.finalized==[("idle-request",None)]


@pytest.mark.parametrize("content_type",["text/event-stream","application/json"])
async def test_model_idle_after_first_byte_is_detectable_failure(tmp_path,monkeypatch,content_type):
    import httpx
    from sandbox_harness.services.sandbox_gateway.gateway import (ModelUpstreamIdleTimeout)
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield (b'data: {"type":"response.output_text.delta","delta":"partial"}\n\n'
                if content_type=="text/event-stream" else b'{"partial":')
            await asyncio.Event().wait()
    endpoint,request,store=await model_gateway_fixture(tmp_path,monkeypatch,Stream(),content_type)
    response=await endpoint("v1/models/codex/responses",request)
    iterator=response.body_iterator.__aiter__();assert await iterator.__anext__()
    with pytest.raises(ModelUpstreamIdleTimeout):await iterator.__anext__()
    await iterator.aclose()
    assert store.finalized==[("idle-request",None)]


async def test_terminal_frame_then_idle_remains_successful(tmp_path,monkeypatch):
    import httpx
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"type":"response.output_text.delta","delta":"ok"}\n\n'
            yield b'data: {"type":"response.completed","response":{"usage":{"input_tokens":2,"output_tokens":3}}}\n\n'
            await asyncio.Event().wait()
    endpoint,request,store=await model_gateway_fixture(tmp_path,monkeypatch,Stream(),"text/event-stream")
    response=await endpoint("v1/models/codex/responses",request)
    iterator=response.body_iterator.__aiter__()
    assert b'output_text' in await iterator.__anext__()
    assert b'response.completed' in await iterator.__anext__()
    with pytest.raises(StopAsyncIteration):await iterator.__anext__()
    assert store.finalized==[("idle-request",5)]


async def test_interrupted_stream_never_settles_an_initial_partial_usage(tmp_path,monkeypatch):
    import httpx
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"type":"message_start","message":{"usage":{"input_tokens":2,"output_tokens":1}}}\n\n'
    endpoint,request,store=await model_gateway_fixture(tmp_path,monkeypatch,Stream(),"text/event-stream")
    response=await endpoint("v1/models/codex/responses",request)
    assert [chunk async for chunk in response.body_iterator]
    assert store.finalized==[("idle-request",None)]


async def test_late_usage_after_terminal_frame_replaces_estimate_once(tmp_path,monkeypatch):
    import httpx
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"type":"response.completed"}\n\n'
            yield b'data: {"usage":{"input_tokens":5,"output_tokens":3}}\n\n'
            yield b'data: [DONE]\n\n'
    endpoint,request,store=await model_gateway_fixture(tmp_path,monkeypatch,Stream(),"text/event-stream")
    response=await endpoint("v1/models/codex/responses",request)
    assert len([chunk async for chunk in response.body_iterator])==3
    assert store.finalized==[("idle-request",None),("idle-request",8)]


async def test_budget_overrun_and_late_usage_settle_once_for_child_and_parent(tmp_path):
    settings=Settings(backend='fake',data_root=tmp_path,
        database_url='sqlite+aiosqlite:///'+str(tmp_path/'settle.db'))
    store=Store(settings.database_url)
    await store.initialize()
    child=claims(settings,nonce="child",token_budget=10,parent_nonce="parent",parent_token_budget=12)
    sibling=claims(settings,nonce="sibling",token_budget=12,parent_nonce="parent",parent_token_budget=12)
    try:
        await store.authorize_capability(child)
        await store.reserve_model_tokens(child,"first",8)
        assert (await store.finalize_model_tokens("first",None))["charged"]==8
        assert (await store.finalize_model_tokens("first",None))["reused"]
        assert (await store.authorize_capability(child,"check"))["token_remaining"]==2
        assert await store.finalize_model_tokens("first",3)==dict(charged=3,reused=False)
        assert await store.finalize_model_tokens("first",1)==dict(charged=3,reused=True)
        assert (await store.authorize_capability(sibling,"check"))["token_remaining"]==9
        await store.reserve_model_tokens(child,"second",4)
        assert (await store.finalize_model_tokens("second",8))["charged"]==8
        assert (await store.authorize_capability(child,"check"))["token_remaining"]==0
        assert (await store.authorize_capability(sibling,"check"))["token_remaining"]==1
        with pytest.raises(ValueError,match="model_token_budget_exhausted"):
            await store.reserve_model_tokens(child,"third",1)
        await store.reserve_model_tokens(sibling,"aborted",1)
        await store.revoke_capability(sibling.nonce,sibling.expires_at)
        assert await store.finalize_model_tokens("aborted",3)==dict(charged=0,reused=True)
    finally:
        await store.close()


@pytest.mark.parametrize("route,amount",[
    ("codex/model",0),("codex/model",True),("codex/model",262145),
    ("model",100),("codex/",100),("codex/model name",100)])
def test_default_output_requires_exact_route_and_positive_integer(route,amount):
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        Settings(model_default_output_tokens={route:amount})


def test_default_output_clamps_to_available_without_expanding_grant():
    payload={}
    assert model_token_reservation(payload,'/responses','generation',600,100,
        unspent=50_000,default_output=16384)==600
    assert payload=={'max_output_tokens':500}
    assert model_token_reservation({},'/responses/compact','compaction',50_000,100,
        default_output=16384)==8292


@pytest.mark.parametrize("streaming",[True,False])
@pytest.mark.parametrize("full_receipt",[True,False])
async def test_output_truncation_settles_only_a_complete_terminal_receipt(
        tmp_path,monkeypatch,streaming,full_receipt):
    import httpx
    usage={"output_tokens":10}
    if full_receipt:usage.update(input_tokens=20,input_tokens_details={"cached_tokens":10})
    final={"status":"incomplete","incomplete_details":{"reason":"max_output_tokens"},"usage":usage}
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            if streaming:
                yield b'data: {"type":"response.created","response":{"usage":{"input_tokens":1}}}\n\n'
                yield b'data: '+json.dumps({"type":"response.incomplete","response":final}).encode()+b'\n\n'
            else:yield json.dumps(final).encode()
    mime="text/event-stream" if streaming else "application/json"
    endpoint,request,store=await model_gateway_fixture(tmp_path,monkeypatch,Stream(),mime)
    response=await endpoint("v1/models/codex/responses",request)
    assert [chunk async for chunk in response.body_iterator]
    assert store.finalized==[("idle-request",21 if full_receipt else None)]


@pytest.mark.parametrize("phase", ["headers", "first", "heartbeats"])
async def test_model_total_deadline_does_not_renew(tmp_path, monkeypatch, phase):
    import httpx
    from sandbox_harness.services.sandbox_gateway import gateway

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            if phase == "first":
                await asyncio.Event().wait()
            while True:
                await asyncio.sleep(.002)
                yield b": heartbeat\n\n"

    endpoint, request, store = await model_gateway_fixture(
        tmp_path, monkeypatch, Stream(), "text/event-stream", total=.08, idle=2)
    if phase == "headers":
        async def slow(*args):
            await asyncio.Event().wait()
        monkeypatch.setattr(gateway, "send_with_start_timeout", slow)
    async with asyncio.timeout(3):
        if phase == "heartbeats":
            response = await endpoint("v1/models/codex/responses", request)
            seen = 0
            with pytest.raises(TimeoutError, match="model_request_total_timeout"):
                async for _ in response.body_iterator:
                    seen += 1
            assert seen > 1
        else:
            with pytest.raises(gateway.HTTPException) as error:
                await endpoint("v1/models/codex/responses", request)
            assert (error.value.status_code, error.value.detail) == (504, "model_request_total_timeout")
    assert store.finalized == [("idle-request", None)]


@pytest.mark.parametrize('streaming',[True,False])
@pytest.mark.parametrize('usage,charge',[
    ({"input_tokens":20,"output_tokens":10,"total_tokens":30,
      "input_tokens_details":{"cached_tokens":10}},21),
    ({"input_tokens":20,"output_tokens":0},20),
    ({"input_tokens":0,"output_tokens":0},None),
    ({"input_tokens":20,"output_tokens":False},None),
    ({"output_tokens":10},None),
    ({"input_tokens":20,"output_tokens":10,"total_tokens":999},None),
    ({"input_tokens":20,"output_tokens":10,"input_tokens_details":{"cached_tokens":21}},None),
])
async def test_failed_response_requires_standalone_consistent_usage(tmp_path,monkeypatch,streaming,usage,charge):
    import httpx
    failed={"status":"failed","error":{"code":"server_error"},"usage":usage}
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            if streaming:
                yield b'data: {"type":"response.created","response":{"usage":{"input_tokens":7}}}\n\n'
                yield b'data: '+json.dumps({"type":"response.failed","response":failed}).encode()+b'\n\n'
            else:yield json.dumps(failed).encode()
    mime="text/event-stream" if streaming else "application/json"
    endpoint,request,store=await model_gateway_fixture(tmp_path,monkeypatch,Stream(),mime)
    response=await endpoint("v1/models/codex/responses",request)
    assert [part async for part in response.body_iterator]
    assert store.finalized==[("idle-request",charge)]


@pytest.mark.parametrize("outcome", ["late", "incomplete", "revoked", "not_sent", "initial_only"])
@pytest.mark.parametrize("harness", [Harness.CLAUDE, Harness.DEEPSEEK, Harness.CODEX])
async def test_model_timeout_collects_only_original_complete_receipt(outcome, harness):
    from collections import defaultdict
    from types import SimpleNamespace
    import httpx
    from sandbox_harness.services.sandbox_gateway import gateway

    class Store:
        async def authorize_capability(self, claims, operation):
            assert operation == "check"
        async def finalize_model_tokens(self, request_id, usage):
            settled.append((request_id, usage))

    class Client:
        calls = 0
        async def send(self, request, stream):
            self.calls += 1
            await release.wait()
            data = b'data: {"type":"message_start","message":{"usage":{"input_tokens":20,"cache_read_input_tokens":100}}}\n\n'
            data += b'data: {"type":"message_delta","usage":{"output_tokens":5}}\n\n'
            if outcome == "initial_only":
                data = b'data: {"type":"message_start","message":{"usage":{"input_tokens":20,"output_tokens":1}}}\n\n'
            if outcome in {"late", "initial_only"}:
                data += b'data: {"type":"message_stop"}\n\n'
            if harness == Harness.CODEX:
                data = b'data: {"type":"response.created","response":{"usage":{"input_tokens":120,"output_tokens":1}}}\n\n'
                if outcome != "incomplete":
                    usage = {"input_tokens": 120, "input_tokens_details": {"cached_tokens": 100}}
                    if outcome == "late":
                        usage["output_tokens"] = 5
                    terminal = {"type": "response.completed", "response": {"status": "completed", "usage": usage}}
                    data += b"data: " + json.dumps(terminal).encode() + b"\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=data)

    pending = defaultdict(set)
    settled = []
    client = Client()
    release = asyncio.Event()
    settings = SimpleNamespace(gateway_model_start_timeout_seconds=.02,
        model_cache_read_budget_percent=10, model_cache_write_budget_percent=125)
    timing = SimpleNamespace(sending=None if outcome == "not_sent" else 1)
    with pytest.raises(gateway.HTTPException) as error:
        await gateway._send_model(client, None, settings, asyncio.get_running_loop().time()+3,
            timing, pending, Store(), SimpleNamespace(nonce="scope", harness=harness), "original")
    assert error.value.status_code == 504 and not settled
    if outcome == "revoked":
        await gateway.close_local_streams({"scope"}, {}, pending)
    elif outcome != "not_sent":
        release.set()
        await asyncio.gather(*pending["scope"])
    await asyncio.sleep(0)
    assert not pending and client.calls == 1
    assert settled == ([("original", 35)] if outcome == "late" else [])
