"""Per-request transport timing for direct model routes. Never inspect trace payloads."""
import time

import httpx


# Keep the existing HTTPX pool bounds. Cover short gaps between tool rounds.
MODEL_LIMITS = httpx.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=30)


class ModelTransportTiming:
    def __init__(self):
        self.started = time.monotonic()
        self.connect_started = None
        self.connected = None
        self.sending = None

    async def trace(self, name, info):
        if name == 'connection.connect_tcp.started':
            self.connect_started = time.monotonic()
        elif name in ('connection.connect_tcp.complete', 'connection.start_tls.complete'):
            self.connected = time.monotonic()
        elif name in ('http11.send_request_headers.started', 'http2.send_request_headers.started'):
            self.sending = time.monotonic()

    def fields(self):
        if self.sending is None:
            return {}
        values = {'model_dispatch_ms': round((self.sending - self.started) * 1000, 3)}
        if self.connect_started is not None and self.connected is not None:
            values['model_connect_ms'] = round((self.connected - self.connect_started) * 1000, 3)
            values['model_connection_reused'] = False
        elif self.connect_started is None:
            values['model_connection_reused'] = True
        return values
