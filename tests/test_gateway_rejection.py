"""Exercise gateway parsing against an isolated, non-billable HTTP upstream."""
import pytest,shutil
import asyncio, httpx, tempfile, socket, json, os
from pathlib import Path
from test_projection_faults import isolated_redis,ready
from sandbox_harness.common.security.capability import CapabilityCodec
from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.contracts.domain import Harness,ThreadCreate,TurnCreate
from sandbox_harness.common.catalog.catalog import HarnessCatalog
from sandbox_harness.services.sandbox_gateway.gateway import create_gateway

@pytest.mark.skipif(not shutil.which("redis-server"), reason="requires private Redis fixture")
async def test_local_http_400(tmp_path,monkeypatch):
    async def provider(reader,writer):
        try:
            await reader.readuntil(b'\r\n\r\n')
            value={"type":"error","error":{"type":"invalid_request_error","code":"invalid_tool_result",
                "param":"messages[4].content[0].tool_use_id","message":"DO_NOT_RETAIN"}}
            b=json.dumps(value).encode()
            writer.write(b'HTTP/1.1 400 Bad Request\r\nContent-Type: application/json\r\nConnection: close\r\nrequest-id: req_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\r\nContent-Length: '+str(len(b)).encode()+b'\r\n\r\n'+b)
            await writer.drain()
        finally:writer.close();await writer.wait_closed()
    for k in list(os.environ):
        if k.startswith('SANDBOX_HARNESS_'):monkeypatch.delenv(k)
    monkeypatch.setenv('SANDBOX_HARNESS_UPSTREAM_CLAUDE_KEY','test-only')
    server=await asyncio.start_server(provider,'127.0.0.1',0)
    with tempfile.TemporaryDirectory(dir=Path('.data').resolve()) as folder:
        sock=Path(folder)/'r.sock'
        with isolated_redis(sock) as cache:
            await ready(sock,cache)
            with socket.socket() as s:
                s.bind(('127.0.0.1',0));port=s.getsockname()[1]
            settings=Settings(_env_file=None,backend='fake',object_backend='local',data_root=tmp_path,
                database_url='sqlite+aiosqlite:///'+str(tmp_path/'gateway.db'),redis_url='unix://'+str(sock),
                gateway_bind_host='127.0.0.1',gateway_proxy_port=port,
                upstream_claude='http://127.0.0.1:'+str(server.sockets[0].getsockname()[1]))
            app=create_gateway(settings)
            async with app.router.lifespan_context(app):
                core=app.state.store.core
                profile=HarnessCatalog().resolve('claude','claude-4.6-sonnet','standard')
                thread=await core.create_thread(ThreadCreate(harness=Harness.CLAUDE,model=profile.model),profile,'owner')
                turn,_,_=await core.create_turn(thread.id,TurnCreate(message='test',idempotency_key='test-400-http'),profile,'owner')
                token,_=CapabilityCodec(settings.gateway_signing_key).issue(thread_id=thread.id,turn_id=turn.id,
                    sandbox_id='fixture',harness=Harness.CLAUDE,model=profile.model,routes=['/v1/models/claude'],
                    ttl_seconds=60,max_requests=5,max_public_requests=1,token_budget=100000)
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://fixture') as h:
                    r=await h.post('/v1/models/claude/v1/messages',headers={'authorization':'Bearer '+token},json={
                        'messages':[{'role':'user','content':'fixture'}],'stream':True,'max_tokens':128})
                    assert r.status_code==400
                    assert await core.latest_model_activity_error(turn.id)=='model_tool_result_invalid'
                    rows=await core.items_after(thread.id)
                    assert 'DO_NOT_RETAIN' not in str(rows) and 'req_aaaa' not in str(rows)
                    assert any('对应关系' in str(row.payload.get('error_message')) for row in rows)
    server.close()
    await server.wait_closed()
