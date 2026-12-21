"""Process-local HTTP admission with exact cluster-budget allocation."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import HTTPException
from starlette.responses import JSONResponse


def process_share(global_limit: int, instance_count: int, instance_index: int) -> int:
    """Split a global integer budget deterministically without over-allocation."""
    if global_limit < instance_count or not 0 <= instance_index < instance_count:
        raise ValueError("service_instance_allocation_invalid")
    base, remainder = divmod(global_limit, instance_count)
    return base + (1 if instance_index < remainder else 0)


class RequestAdmission:
    def __init__(self, limits: dict[str, int], *, wait_milliseconds: int,
                 retry_after_seconds: int = 1):
        self.limits=dict(limits)
        self._semaphores = {name: asyncio.Semaphore(limit) for name, limit in limits.items()}
        self.wait_seconds = wait_milliseconds / 1000
        self.retry_after_seconds = retry_after_seconds

    @asynccontextmanager
    async def acquire(self, category: str):
        semaphore = self._semaphores[category]
        try:
            if self.wait_seconds == 0:
                # wait_for(timeout=0) cancels even a ready acquire coroutine.
                # An unlocked asyncio.Semaphore acquires without yielding.
                if semaphore.locked():
                    raise TimeoutError
                await semaphore.acquire()
            else:
                await asyncio.wait_for(semaphore.acquire(), timeout=self.wait_seconds)
        except TimeoutError as exc:
            raise HTTPException(429, "request_capacity_exhausted", headers={
                "Retry-After": str(self.retry_after_seconds)}) from exc
        try:
            yield
        finally:
            semaphore.release()


class RequestAdmissionMiddleware:
    """Hold one admission slot through the complete ASGI response body."""
    def __init__(self,app,*,admission:RequestAdmission,classifier):
        self.app=app;self.admission=admission;self.classifier=classifier

    async def __call__(self,scope,receive,send):
        if scope.get("type")!="http":
            await self.app(scope,receive,send);return
        category=self.classifier(scope)
        if category is None:
            await self.app(scope,receive,send);return
        try:
            async with self.admission.acquire(category):
                await self.app(scope,receive,send)
        except HTTPException as exc:
            response=JSONResponse({"detail":exc.detail},status_code=exc.status_code,
                headers=exc.headers)
            await response(scope,receive,send)
