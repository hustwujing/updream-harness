import asyncio

import httpx
import pytest

from sandbox_harness.common.observability.http import observed_async_client
from sandbox_harness.common.observability.schema import sanitize_fields
from sandbox_harness.services.sandbox_gateway.model_transport import MODEL_LIMITS, ModelTransportTiming


@pytest.mark.asyncio
async def test_model_connection_survives_tool_gap_and_opens_again_after_server_close():
    connections = 0
    async def serve(reader, writer):
        nonlocal connections
        connections += 1
        try:
            for n in range(2):
                await reader.readuntil(b"\r\n\r\n")
                close = b"Connection: close\r\n" if n else b""
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n" + close + b"\r\n")
                await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(serve, '127.0.0.1', 0)
    port = server.sockets[0].getsockname()[1]
    async with server, observed_async_client('model-provider', limits=MODEL_LIMITS, trust_env=False) as client:
        for i, reused in enumerate([False, True, False]):
            if i == 1:
                await asyncio.sleep(5.2)
            probe = ModelTransportTiming()
            response = await client.get(f'http://127.0.0.1:{port}/', extensions={'trace':probe.trace})
            assert response.status_code == 200
            fields = sanitize_fields(probe.fields(), strict=True)
            assert fields['updream.model_connection_reused'] is reused
            assert fields['updream.model_dispatch_ms'] >= fields.get('updream.model_connect_ms', 0)
            assert ('updream.model_connect_ms' in fields) == (not reused)
    assert connections == 2


@pytest.mark.asyncio
async def test_no_trace_payload_retained_or_unknown_transport_counted_as_reused():
    probe = ModelTransportTiming()
    for name in ('unknown', 'connection.connect_tcp.started', 'connection.connect_tcp.complete',
                 'connection.start_tls.complete'):
        await probe.trace(name, {'secret':'never-copy'})
    assert not probe.fields()
    await probe.trace('http2.send_request_headers.started', {})
    assert probe.fields()['model_connection_reused'] is False
    assert 'never-copy' not in repr(vars(probe))
