"""Provider TTL policy shared by Primary Turns and sandbox Jobs."""
from __future__ import annotations

from datetime import datetime, timezone
import time

from sandbox_harness.common.configuration.config import sandbox_duration


class SandboxRenewal:
    def __init__(self, settings, provider: str):
        self.interval = sandbox_duration(settings, provider, "sandbox_renew_interval_seconds")
        self.threshold = sandbox_duration(settings, provider, "sandbox_renew_before_expiry_seconds")
        self.next_check = 0.0

    @staticmethod
    def remaining(sandbox) -> float | None:
        values = []
        if sandbox.expires_at is not None:
            values.append((sandbox.expires_at - datetime.now(timezone.utc)).total_seconds())
        monotonic = getattr(sandbox, "expires_at_monotonic", 0)
        if monotonic:
            values.append(monotonic - time.monotonic())
        return min(values) if values else None

    async def check(self, backend, sandbox, *, force_check: bool = False) -> bool:
        timestamp = time.monotonic()
        if not force_check and timestamp < self.next_check:
            return False
        remaining = self.remaining(sandbox)
        if remaining is None or remaining <= self.threshold:
            await backend.renew(sandbox, force=True)
            self.next_check = time.monotonic() + self.interval
            return True
        self.next_check = timestamp + self.interval
        return False
