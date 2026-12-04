"""Background delivery of signed task notifications to configured application endpoints."""
import asyncio
import hashlib
import hmac
import time
from urllib.parse import urlsplit

import httpx

from .internal_task_view import internal_task_view


async def deliver_internal_task_webhooks(store, settings, *, transport=None):
    clients = {}
    for appid, config in settings.internal_task_webhooks.items():
        url = config.get("webhook_url", "")
        endpoint = urlsplit(url)
        secret = config.get("webhook_secret", "")
        if endpoint.scheme == "https" and endpoint.hostname and not endpoint.username and len(secret) >= 32:
            clients[appid] = (url, secret)
    if not clients:
        return
    for task in await store.internal_tasks_to_observe(clients):
        value = await internal_task_view(store, task.id, task.owner_id, settings.turn_priority_levels)
        await store.record_internal_task_status(task.id, value)
    async with httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False,
                                 transport=transport) as http:
        async def deliver(row):
            url, secret = clients[row.client_id]
            timestamp = str(int(time.time()))
            body = row.payload_json.encode()
            signature = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
            try:
                async with http.stream("POST", url, content=body, headers={
                    "Content-Type": "application/json", "X-Webhook-Id": row.id,
                    "X-Webhook-Timestamp": timestamp, "X-Webhook-Signature": signature,
                }) as response:
                    delivered = response.is_success
            except (httpx.HTTPError, TimeoutError):
                delivered = False
            await store.finish_internal_task_webhook(row.id, row.claim_id, delivered)

        await asyncio.gather(*(deliver(row) for row in await store.claim_internal_task_webhooks(clients)))
