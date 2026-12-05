"""Bounded Redis cache for the current public standalone-task projection."""
from __future__ import annotations

import hashlib
import json

from redis.asyncio import Redis
from redis.exceptions import RedisError


class TaskProjectionCacheUnavailable(RuntimeError):
    pass


def projection_policy_digest(settings) -> str:
    value = {
        "schema_version": 1,
        "max_bytes": settings.task_projection_max_bytes,
        "recent_steps_limit": settings.task_projection_recent_steps_limit,
        "latest_message_max_characters": settings.task_projection_latest_message_max_characters,
        "pending_actions_limit": settings.task_projection_pending_actions_limit,
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()


class TaskProjectionCache:
    PENDING_TTL_SECONDS = 30

    def __init__(self, url: str, prefix: str, *, policy_digest: str):
        self.redis = Redis.from_url(url, decode_responses=True, socket_connect_timeout=2,
                                    socket_timeout=2)
        self.prefix = prefix
        self.policy_digest = policy_digest

    def key(self, owner_id: str, task_id: str) -> str:
        return f"{self.prefix}task-projection:{owner_id}:{task_id}"

    async def initialize(self):
        try:
            await self.redis.ping()
        except (RedisError, TimeoutError) as exc:
            raise TaskProjectionCacheUnavailable("task_projection_redis_unavailable") from exc

    async def close(self):
        await self.redis.aclose()

    async def read(self, owner_id: str, task_id: str, *, known_generation: int | None = None):
        key = self.key(owner_id, task_id)
        try:
            state, raw_generation, policy = await self.redis.hmget(
                key, "state", "generation", "policy_digest")
            if not state:
                return None
            generation = int(raw_generation or 0)
            if state == "pending":
                return {"state":"pending", "generation":generation}
            if state == "ready" and policy != self.policy_digest:
                return {"state":"stale", "generation":generation}
            if state != "ready":
                return None
            if known_generation is not None and known_generation == generation:
                return {"state":"not_modified", "generation":generation}
            body = await self.redis.hget(key, "body")
            if body is None:
                return None
            return {"state":"ready", "generation":generation, "body":json.loads(body)}
        except (RedisError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
            raise TaskProjectionCacheUnavailable("task_projection_redis_unavailable") from exc

    async def mark_pending(self, owner_id: str, task_id: str, generation: int):
        key = self.key(owner_id, task_id)
        script = """
        if redis.call('EXISTS', KEYS[1]) == 0 then
          redis.call('HSET', KEYS[1], 'state', 'pending', 'generation', ARGV[1],
                     'policy_digest', ARGV[2])
          redis.call('EXPIRE', KEYS[1], ARGV[3])
          return 1
        end
        return 0
        """
        try:
            return bool(await self.redis.eval(script, 1, key, str(generation),
                self.policy_digest, str(self.PENDING_TTL_SECONDS)))
        except (RedisError, TimeoutError) as exc:
            raise TaskProjectionCacheUnavailable("task_projection_redis_unavailable") from exc

    async def write(self, owner_id: str, task_id: str, generation: int, body: dict, *, ttl: int):
        key = self.key(owner_id, task_id)
        encoded = json.dumps(body, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), default=str)
        script = """
        local current = tonumber(redis.call('HGET', KEYS[1], 'generation') or '-1')
        local incoming = tonumber(ARGV[1])
        if current > incoming then return -1 end
        if current == incoming and redis.call('HGET', KEYS[1], 'state') == 'ready' then
          local body = redis.call('HGET', KEYS[1], 'body')
          if body ~= ARGV[3] then return -2 end
          redis.call('EXPIRE', KEYS[1], ARGV[4])
          return 0
        end
        redis.call('HSET', KEYS[1], 'state', 'ready', 'generation', ARGV[1],
                   'policy_digest', ARGV[2], 'body', ARGV[3])
        redis.call('EXPIRE', KEYS[1], ARGV[4])
        return 1
        """
        try:
            result = int(await self.redis.eval(script, 1, key, str(generation),
                self.policy_digest, encoded, str(ttl)))
        except (RedisError, TimeoutError) as exc:
            raise TaskProjectionCacheUnavailable("task_projection_redis_unavailable") from exc
        if result == -2:
            raise RuntimeError("task_projection_generation_collision")
        return result >= 0

    async def delete(self, owner_id: str, task_id: str):
        try:
            await self.redis.delete(self.key(owner_id, task_id))
        except (RedisError, TimeoutError) as exc:
            raise TaskProjectionCacheUnavailable("task_projection_redis_unavailable") from exc
