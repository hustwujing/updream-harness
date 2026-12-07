"""Redis-only replay protection for signed mutating task requests."""
from __future__ import annotations

from redis.asyncio import Redis
from redis.exceptions import RedisError


class InternalTaskNonceUnavailable(RuntimeError):
    pass


class InternalTaskNonceCache:
    def __init__(self, url: str, prefix: str):
        self.redis=Redis.from_url(url,decode_responses=True,socket_connect_timeout=2,socket_timeout=2)
        self.prefix=prefix

    async def initialize(self):
        try:await self.redis.ping()
        except (RedisError,TimeoutError) as exc:
            raise InternalTaskNonceUnavailable("task_nonce_redis_unavailable") from exc

    async def close(self):
        await self.redis.aclose()

    async def claim_internal_task_nonce(self,appid,nonce,expires_at):
        from sandbox_harness.common.contracts.domain import now
        ttl=max(1,int((expires_at-now()).total_seconds()))
        try:
            return bool(await self.redis.set(
                f"{self.prefix}task-nonce:{appid}:{nonce}","1",ex=ttl,nx=True))
        except (RedisError,TimeoutError) as exc:
            raise InternalTaskNonceUnavailable("task_nonce_redis_unavailable") from exc
