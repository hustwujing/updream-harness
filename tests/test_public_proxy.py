import base64

import pytest

from sandbox_harness.services.sandbox_gateway.public_proxy import (DestinationDenied, DestinationPolicy, proxy_token, public_address, reject)
from sandbox_harness.services.sandbox_gateway.public_proxy import (authority_header, parse_authority)


def test_proxy_allows_public_and_rejects_internal_addresses():
    assert public_address("1.1.1.1")
    for address in ("127.0.0.1", "169.254.169.254", "10.0.0.1", "172.31.0.1", "192.168.1.1", "::1"):
        assert not public_address(address)


async def test_public_proxy_connect_failure_is_wrapped_with_safe_dimensions(monkeypatch):
    import asyncio
    from sandbox_harness.services.sandbox_gateway.public_proxy import (PublicProxyConnectError, connect_public)
    for failure in (ConnectionRefusedError('private.example'),OSError('private.example'),
            TimeoutError('private.example')):
        async def refused(*args,**kwargs):raise failure
        monkeypatch.setattr(asyncio,'open_connection',refused)
        with pytest.raises(PublicProxyConnectError) as error:
            await connect_public('8.8.8.8',443,.01)
        assert error.value.exception_type==type(failure).__name__
        assert error.value.address_family=='ipv4'
        assert error.value.attempts==1 and error.value.candidate_count==1
        assert 'private.example' not in str(error.value)


async def test_public_proxy_falls_back_across_address_families_with_safe_telemetry(monkeypatch):
    import asyncio,errno
    import sandbox_harness.services.sandbox_gateway.public_proxy as proxy_module
    from sandbox_harness.services.sandbox_gateway.public_proxy import connect_public
    events=[];attempted=[]
    class Writer:
        def close(self):pass
        async def wait_closed(self):pass
    async def connect(address,port):
        attempted.append(address)
        if ':' in address:raise OSError(errno.ENETUNREACH,'private.example')
        return object(),Writer()
    monkeypatch.setattr(asyncio,'open_connection',connect)
    monkeypatch.setattr(proxy_module,'event',lambda name,**fields:events.append((name,fields)))
    reader,writer=await connect_public(['2001:4860:4860::8888','8.8.8.8'],443,1)
    assert reader is not None and writer is not None
    assert attempted==['2001:4860:4860::8888','8.8.8.8']
    name,fields=events[0]
    assert name=='public_proxy.connect_recovered'
    assert fields=={'attempt_count':2,'candidate_count':2,'address_family':'ipv4',
        'attempted_families':'ipv6,ipv4','failed_families':'ipv6'}
    assert 'private.example' not in repr(events)


async def test_public_proxy_staggers_a_second_family_when_first_hangs(monkeypatch):
    import asyncio,time
    from sandbox_harness.services.sandbox_gateway.public_proxy import connect_public
    cancelled=asyncio.Event()
    class Writer:
        def close(self):pass
        async def wait_closed(self):pass
    async def connect(address,port):
        if ':' in address:
            try:await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.set();raise
        return object(),Writer()
    monkeypatch.setattr(asyncio,'open_connection',connect)
    started=time.monotonic()
    await connect_public(['2001:4860:4860::8888','8.8.8.8'],443,2)
    elapsed=time.monotonic()-started
    assert .20<=elapsed<1
    assert cancelled.is_set()


async def test_public_proxy_reports_all_failed_candidates_without_targets(monkeypatch):
    import asyncio,errno
    from sandbox_harness.services.sandbox_gateway.public_proxy import (PublicProxyConnectError,connect_public)
    async def connect(address,port):
        if ':' in address:raise OSError(errno.ENETUNREACH,'ipv6-target.example')
        raise ConnectionRefusedError(errno.ECONNREFUSED,'ipv4-target.example')
    monkeypatch.setattr(asyncio,'open_connection',connect)
    with pytest.raises(PublicProxyConnectError) as error:
        await connect_public(['2001:4860:4860::8888','8.8.8.8'],443,1)
    assert error.value.address_family=='mixed'
    assert error.value.attempts==2 and error.value.candidate_count==2
    assert error.value.failed_families=='ipv6,ipv4'
    assert error.value.errno_value==errno.ECONNREFUSED
    assert 'target.example' not in str(error.value)


async def test_public_proxy_connect_and_unexpected_failures_keep_distinct_severity(monkeypatch):
    import asyncio,logging,time
    from types import SimpleNamespace
    import sandbox_harness.services.sandbox_gateway.public_proxy as proxy_module
    from sandbox_harness.services.sandbox_gateway.public_proxy import (PublicProxyConnectError, start_proxy)
    events=[]
    monkeypatch.setattr(proxy_module,'event',lambda name,**fields:events.append((name,fields)))
    async def resolve(host,port,policy=None):return '8.8.8.8'
    monkeypatch.setattr(proxy_module,'resolve_public',resolve)
    async def authorize(token):
        return SimpleNamespace(nonce='grant',expires_at=time.time()+60,turn_id='turn',
            thread_id='thread',sandbox_id='sandbox')
    async def exchange(connect):
        monkeypatch.setattr(proxy_module,'connect_public',connect)
        server=await start_proxy('127.0.0.1',0,authorize,connect_timeout=1)
        reader,writer=await asyncio.open_connection('127.0.0.1',server.sockets[0].getsockname()[1])
        try:
            auth=base64.b64encode(b'capability:').decode()
            writer.write(f'CONNECT private.example:443 HTTP/1.1\r\nProxy-Authorization: Basic {auth}\r\n\r\n'.encode())
            await writer.drain();return await reader.read()
        finally:
            writer.close();server.close();await server.wait_closed()
    async def unreachable(address,port,timeout):
        raise PublicProxyConnectError('ConnectionRefusedError','ipv4')
    assert b'502' in await exchange(unreachable)
    name,fields=next(row for row in events if row[0]=='public_proxy.unreachable')
    assert fields['level']==logging.WARNING and fields['failure_stage']=='connect'
    assert fields['error_code']=='ConnectionRefusedError' and fields['address_family']=='ipv4'
    assert 'private.example' not in repr(events) and '8.8.8.8' not in repr(events)
    events.clear()
    async def unexpected(address,port,timeout):raise RuntimeError('private.example')
    assert b'502' in await exchange(unexpected)
    name,fields=next(row for row in events if row[0]=='public_proxy.failed')
    assert fields['level']==logging.ERROR and fields['failure_stage']=='connect'
    assert fields['error_code']=='RuntimeError'
    assert 'private.example' not in repr(events) and '8.8.8.8' not in repr(events)
    events.clear()
    class FailedRelayReader:
        async def read(self,*args):raise OSError('private.example')
    class UpstreamWriter:
        def write(self,*args):pass
        async def drain(self):pass
        def close(self):pass
    async def relay_failure(address,port,timeout):return FailedRelayReader(),UpstreamWriter()
    assert b'200 Connection Established' in await exchange(relay_failure)
    name,fields=next(row for row in events if row[0]=='public_proxy.failed')
    assert fields['level']==logging.ERROR and fields['failure_stage']=='relay'
    assert fields['error_code']=='OSError'
    assert 'private.example' not in repr(events) and '8.8.8.8' not in repr(events)


@pytest.mark.parametrize("password", ["", "turn"])
def test_proxy_requires_dynamic_capability_basic_auth(password):
    token = "signed.turn.capability"
    encoded = base64.b64encode((token + ":" + password).encode()).decode()
    assert proxy_token({"proxy-authorization": "Basic " + encoded}) == token
    with pytest.raises(ValueError, match="required"):
        proxy_token({})


def test_destination_policy_supports_exact_wildcard_ip_and_cidr_rules():
    policy = DestinationPolicy(
        ["allowed.example", "*.assets.example", "1.1.1.0/24"],
        ["blocked.allowed.example", "*.private.assets.example", "1.1.1.9"],
    )
    policy.check("allowed.example", {"8.8.8.8"})
    policy.check("cdn.assets.example", {"8.8.4.4"})
    policy.check("resolver.example", {"1.1.1.8"})
    with pytest.raises(DestinationDenied):
        policy.check("other.example", {"8.8.8.8"})
    with pytest.raises(DestinationDenied):
        policy.check("assets.example", {"8.8.8.8"})
    with pytest.raises(DestinationDenied):
        policy.check("blocked.allowed.example", {"8.8.8.8"})
    with pytest.raises(DestinationDenied):
        policy.check("cdn.private.assets.example", {"8.8.8.8"})
    with pytest.raises(DestinationDenied):
        policy.check("allowed.example", {"1.1.1.9"})


def test_destination_policy_normalizes_domains_and_rejects_invalid_rules():
    DestinationPolicy(["EXAMPLE.COM."], []).check("example.com", {"8.8.8.8"})
    DestinationPolicy([], ["*"])
    for value in ("https://example.com", "example.com/path", "*.127.0.0.1", "10.0.0.0/not-a-prefix"):
        with pytest.raises(ValueError, match="Invalid"):
            DestinationPolicy([value], [])


def test_proxy_authority_normalizes_idna_ip_and_default_ports():
    assert parse_authority("EXAMPLE.COM:80",80)==("example.com",80)
    assert parse_authority("[2001:4860:4860::8888]:443",80)==("2001:4860:4860::8888",443)
    assert parse_authority("例子.测试",80)[0].startswith("xn--")
    assert authority_header("1.1.1.1",80,80)=="1.1.1.1"
    assert authority_header("2001:4860:4860::8888",443,80)=="[2001:4860:4860::8888]:443"


async def test_active_public_tunnel_is_registered_and_cancelled_on_revocation(monkeypatch):
    import asyncio,time
    from collections import defaultdict
    from types import SimpleNamespace
    from sandbox_harness.services.sandbox_gateway.public_proxy import (start_proxy)
    registry=defaultdict(set)
    async def echo(reader,writer):
        try:
            await reader.read()
        finally:writer.close()
    server=await asyncio.start_server(echo,'127.0.0.1',0)
    port=server.sockets[0].getsockname()[1]
    async def resolve(host,port,policy=None):return '127.0.0.1'
    monkeypatch.setattr('sandbox_harness.services.sandbox_gateway.public_proxy.resolve_public',resolve)
    async def authorize(token):return SimpleNamespace(nonce='grant',expires_at=time.time()+60)
    proxy=await start_proxy('127.0.0.1',0,authorize,connections=registry)
    reader,writer=await asyncio.open_connection('127.0.0.1',proxy.sockets[0].getsockname()[1])
    try:
        auth=base64.b64encode(b'capability:').decode()
        writer.write(f'CONNECT public.test:{port} HTTP/1.1\r\nProxy-Authorization: Basic {auth}\r\n\r\n'.encode());await writer.drain()
        assert b'200' in await reader.readuntil(b'\r\n\r\n')
        assert len(registry['grant'])==1
        tasks=list(registry['grant'])
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        assert await asyncio.wait_for(reader.read(),1)==b''
        assert not registry
    finally:
        writer.close();await writer.wait_closed();proxy.close();server.close()
        await proxy.wait_closed();await server.wait_closed()


async def test_proxy_returns_distinct_policy_denied_code(monkeypatch):
    import asyncio,time
    from types import SimpleNamespace
    from sandbox_harness.services.sandbox_gateway.public_proxy import (start_proxy)
    async def denied(host,port,policy=None):
        raise DestinationDenied("denied")
    monkeypatch.setattr('sandbox_harness.services.sandbox_gateway.public_proxy.resolve_public',denied)
    async def authorize(token):return SimpleNamespace(nonce='grant',expires_at=time.time()+60)
    proxy=await start_proxy('127.0.0.1',0,authorize,policy=DestinationPolicy([],['blocked.example']))
    reader,writer=await asyncio.open_connection('127.0.0.1',proxy.sockets[0].getsockname()[1])
    try:
        auth=base64.b64encode(b'capability:').decode()
        writer.write(f'CONNECT blocked.example:443 HTTP/1.1\r\nProxy-Authorization: Basic {auth}\r\n\r\n'.encode())
        await writer.drain();response=await reader.read()
        assert b'HTTP/1.1 403 Forbidden' in response
        assert b'X-Sandbox-Proxy-Error: destination_denied' in response
    finally:
        writer.close();await writer.wait_closed();proxy.close();await proxy.wait_closed()


@pytest.mark.parametrize("password",["","turn"])
async def test_proxy_selects_destination_policy_from_capability(monkeypatch,password):
    import asyncio,time
    from types import SimpleNamespace
    from sandbox_harness.services.sandbox_gateway.public_proxy import (start_proxy)
    restricted=DestinationPolicy(['bilibili.com','*.bilibili.com'],[])
    public=DestinationPolicy([],[])
    async def resolve(host,port,policy=None):
        policy.check(host,{'8.8.8.8'})
        return '127.0.0.1'
    monkeypatch.setattr('sandbox_harness.services.sandbox_gateway.public_proxy.resolve_public',resolve)
    async def authorize(token):
        return SimpleNamespace(nonce=token,expires_at=time.time()+60,
            network_access='public' if token == 'public' else 'restricted')
    async def upstream(reader,writer):
        try:await reader.read()
        finally:writer.close()
    server=await asyncio.start_server(upstream,'127.0.0.1',0)
    upstream_port=server.sockets[0].getsockname()[1]
    proxy=await start_proxy('127.0.0.1',0,authorize,policy=restricted,
        policy_selector=lambda claims: public if claims.network_access == 'public' else restricted)
    port=proxy.sockets[0].getsockname()[1]
    async def request(token):
        reader,writer=await asyncio.open_connection('127.0.0.1',port)
        auth=base64.b64encode((token+':'+password).encode()).decode()
        writer.write(f'CONNECT example.com:{upstream_port} HTTP/1.1\r\nProxy-Authorization: Basic {auth}\r\n\r\n'.encode())
        await writer.drain();response=await reader.readuntil(b'\r\n\r\n')
        writer.close();await writer.wait_closed()
        return response
    try:
        assert b'403 Forbidden' in await request('restricted')
        assert b'200 Connection Established' in await request('public')
    finally:
        proxy.close();server.close();await proxy.wait_closed();await server.wait_closed()


async def test_http_proxy_canonicalizes_authority_and_rejects_ambiguous_framing(monkeypatch):
    import asyncio,time
    from types import SimpleNamespace
    from sandbox_harness.services.sandbox_gateway.public_proxy import (start_proxy)
    captured=[]
    async def upstream(reader,writer):
        try:
            captured.append(await reader.readuntil(b'\r\n\r\n'))
            writer.write(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK')
            await writer.drain()
        finally:writer.close()
    server=await asyncio.start_server(upstream,'127.0.0.1',0)
    upstream_port=server.sockets[0].getsockname()[1]
    async def resolve(host,port,policy=None):return '127.0.0.1'
    monkeypatch.setattr('sandbox_harness.services.sandbox_gateway.public_proxy.resolve_public',resolve)
    async def authorize(token):return SimpleNamespace(nonce='grant',expires_at=time.time()+60)
    proxy=await start_proxy('127.0.0.1',0,authorize,maximum_body=4,
        body_idle_timeout=.02,body_total_timeout=.1)
    proxy_port=proxy.sockets[0].getsockname()[1]
    auth=base64.b64encode(b'capability:').decode()
    async def exchange(raw,read_timeout=1):
        reader,writer=await asyncio.open_connection('127.0.0.1',proxy_port)
        writer.write(raw);await writer.drain()
        try:return await asyncio.wait_for(reader.read(),read_timeout)
        finally:writer.close();await writer.wait_closed()
    target=f'http://allowed.example:{upstream_port}/resource'
    try:
        mismatch=await exchange((f'GET {target} HTTP/1.1\r\nHost: denied.example\r\n'
            f'Proxy-Authorization: Basic {auth}\r\n\r\n').encode())
        assert b'destination_denied' in mismatch and captured==[]
        duplicate=await exchange((f'GET {target} HTTP/1.1\r\nHost: allowed.example:{upstream_port}\r\n'
            f'Host: allowed.example:{upstream_port}\r\nProxy-Authorization: Basic {auth}\r\n\r\n').encode())
        assert b'destination_rejected' in duplicate and captured==[]
        response=await exchange((f'GET {target} HTTP/1.1\r\n'
            f'Proxy-Authorization: Basic {auth}\r\n\r\n').encode())
        assert b'200 OK' in response
        assert f'Host: allowed.example:{upstream_port}\r\n'.encode() in captured[0]
        too_large=await exchange((f'POST {target} HTTP/1.1\r\nProxy-Authorization: Basic {auth}\r\n'
            'Content-Length: 5\r\n\r\n').encode())
        assert b'413 Payload Too Large' in too_large and b'request_too_large' in too_large
        conflicting=await exchange((f'POST {target} HTTP/1.1\r\nProxy-Authorization: Basic {auth}\r\n'
            'Content-Length: 1\r\nContent-Length: 2\r\n\r\n').encode())
        assert b'destination_rejected' in conflicting
        stalled=await exchange((f'POST {target} HTTP/1.1\r\nProxy-Authorization: Basic {auth}\r\n'
            'Content-Length: 3\r\n\r\nx').encode())
        assert b'408 Request Timeout' in stalled and b'request_body_timeout' in stalled
    finally:
        proxy.close();server.close();await proxy.wait_closed();await server.wait_closed()


async def test_resolver_checks_all_answers_against_address_policy(monkeypatch):
    import asyncio,socket
    from sandbox_harness.services.sandbox_gateway.public_proxy import (resolve_public)
    class Loop:
        async def getaddrinfo(self,host,port,type):
            assert host == 'allowed.example' and port == 443 and type == socket.SOCK_STREAM
            return [(socket.AF_INET6,socket.SOCK_STREAM,6,'',('2001:4860:4860::8888',443,0,0)),
                (socket.AF_INET6,socket.SOCK_STREAM,6,'',('2606:4700:4700::1111',443,0,0)),
                (socket.AF_INET,socket.SOCK_STREAM,6,'',('8.8.8.8',443)),
                (socket.AF_INET,socket.SOCK_STREAM,6,'',('1.1.1.9',443))]
    monkeypatch.setattr(asyncio,'get_running_loop',lambda:Loop())
    assert await resolve_public('ALLOWED.EXAMPLE.',443,DestinationPolicy(['allowed.example'],[])) == [
        '2001:4860:4860::8888','8.8.8.8','2606:4700:4700::1111','1.1.1.9']
    with pytest.raises(DestinationDenied):
        await resolve_public('allowed.example',443,DestinationPolicy(['allowed.example'],['1.1.1.0/24']))


async def test_proxy_error_response_exposes_stable_actionable_code():
    import asyncio
    async def handler(reader, writer):
        await reject(writer, 502, "destination_unreachable")
        writer.close()
    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    reader, writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
    try:
        response = await reader.read()
        assert b"HTTP/1.1 502 Bad Gateway" in response
        assert b"X-Sandbox-Proxy-Error: destination_unreachable" in response
        assert response.endswith(b"destination_unreachable\n")
    finally:
        writer.close();await writer.wait_closed();server.close();await server.wait_closed()



@pytest.mark.parametrize("userinfo", [":turn","token","token:unexpected","token:turn:extra"])
def test_proxy_rejects_malformed_userinfo(userinfo):
    encoded=base64.b64encode(userinfo.encode()).decode()
    with pytest.raises(ValueError,match="Invalid proxy capability"):
        proxy_token({"proxy-authorization":"Basic "+encoded})
