"""Process-local input calibration. Only keyed digests and counts survive a call."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import secrets
import time


@dataclass(frozen=True, slots=True)
class Estimate:
    scope: bytes
    digest: bytes
    count: int
    full: int
    candidate: int
    matched: bool
    started: float
    reason: str = "cold"
    options: bytes = b""
    metadata_size: int = 0


def _claude_history_item(item):
    """Ignore only a movable, empty-cost native ephemeral cache breakpoint."""
    if not isinstance(item, dict) or not isinstance(item.get("content"), list):
        return item, 0
    blocks = []
    removed = 0
    for block in item["content"]:
        if isinstance(block, dict) and block.get("cache_control") == {"type": "ephemeral"}:
            block = {k: v for k, v in block.items() if k != "cache_control"}
            removed += 1
        blocks.append(block)
    return {**item, "content": blocks}, removed


class InputCalibration:
    """One last successful request per grant. A later start fences older replies."""

    def __init__(self, capacity=4096, ttl=900):
        self.capacity = capacity
        self.ttl = ttl
        self._secret = secrets.token_bytes(32)
        self._slots = asyncio.Semaphore(2)
        self._entries: OrderedDict[bytes, tuple[Estimate, int | None]] = OrderedDict()

    def _hash(self, value):
        data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                          allow_nan=False).encode()
        return hashlib.blake2b(data, key=self._secret, digest_size=32).digest()

    async def begin(self, scope, payload, full, size, *, generation=True, protocol=(), claude=False):
        key = self._hash((scope, claude))
        now = time.monotonic()
        while self._entries and now - next(iter(self._entries.values()))[0].started >= self.ttl:
            self._entries.popitem(last=False)
        prior = self._entries.pop(key, None)
        if not generation or not 0 < full < size <= 16 * 1024**2:
            return None
        field = "input" if "input" in payload else "messages"
        history = payload.get(field)
        if (not isinstance(history, list) or not history or len(history)>4096
                or payload.get("previous_response_id") or payload.get("conversation")):
            return None
        if self._slots.locked():
            return None
        pending = Estimate(key, b"", len(history), full, full, False, now)
        self._entries[key] = (pending, None)
        if len(self._entries) > self.capacity:
            self._entries.popitem(last=False)
        if size >= 128 * 1024 or len(history) > 128:
            await self._slots.acquire()
            try:
                future = asyncio.get_running_loop().run_in_executor(
                    None, self._compute, pending, prior, payload, field, protocol, claude)
            except BaseException:
                self._slots.release()
                raise
            future.add_done_callback(lambda _: self._slots.release())
            ticket = await asyncio.shield(future)
        else:
            ticket = self._compute(pending, prior, payload, field, protocol, claude)
        if self._entries.get(key, (None,))[0] is not pending:
            return None
        self._entries[key] = (ticket, None)
        return ticket

    def _compute(self, pending, prior, payload, field, protocol, claude):
        history = payload[field]
        full = pending.full
        # Frame each item with a fixed-size digest. This bounds scratch space to
        # one serialized item and lets us compare the exact prior list prefix.
        # Per-request tracing metadata may vary even on a pure append. Keep
        # context-bearing options strict, and bound any skipped byte difference.
        transient = {"client_metadata", "metadata"}
        metadata_size = len(json.dumps({k:v for k,v in payload.items() if k in transient},
            ensure_ascii=False, separators=(",", ":")).encode())
        options = self._hash([protocol, field,
            {k:v for k,v in payload.items() if k != field and k not in transient}])
        digest = self._hash(field)
        matched = False
        candidate = full
        reason = "cold" if not prior else "no_receipt" if not prior[1] else "not_appended"
        marker_bytes = 0
        for index, item in enumerate(history, start=1):
            if claude and field == "messages":
                item, removed = _claude_history_item(item)
                # Bound drift even when the old marker disappears entirely.
                marker_bytes += 64 * removed
            digest = hashlib.blake2b(digest + self._hash(item), digest_size=32).digest()
            if prior and index == prior[0].count and index < len(history):
                previous, actual = prior
                if not actual:
                    continue
                if previous.options != options:
                    reason = "options_changed"
                elif previous.digest != digest:
                    reason = "history_changed"
                elif full < previous.full or max(metadata_size, previous.metadata_size) > 4096:
                    reason = "estimate_changed"
                else:
                    delta = full - previous.full + max(0, previous.metadata_size - metadata_size)
                    candidate = (actual * 105 + 99) // 100 + 512 + delta
                    matched = True
                    reason = "append"
        return Estimate(pending.scope, digest, len(history), full, candidate, matched, pending.started,
                        reason, options, metadata_size + marker_bytes)

    def finish(self, ticket, actual):
        entry = self._entries.get(ticket.scope)
        if not entry or entry[0] is not ticket or entry[1] is not None:
            return
        if type(actual) is int and 0 < actual <= 64 * 1024**2:
            self._entries[ticket.scope] = (ticket, actual)
        else:
            self._entries.pop(ticket.scope, None)
