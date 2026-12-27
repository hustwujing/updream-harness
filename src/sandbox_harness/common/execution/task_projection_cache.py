"""Bounded Redis cache for the current public standalone-task projection."""
from __future__ import annotations

import hashlib
import json
import time

from redis.asyncio import Redis
from redis.exceptions import RedisError


class TaskProjectionCacheUnavailable(RuntimeError):
    pass


def projection_policy_digest(settings) -> str:
    value = {
        "schema_version": 5,  # task errors carry a stage and actionable public guidance
        "max_bytes": settings.task_projection_max_bytes,
        "recent_steps_limit": settings.task_projection_recent_steps_limit,
        "latest_message_max_characters": settings.task_projection_latest_message_max_characters,
        "pending_actions_limit": settings.task_projection_pending_actions_limit,
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()


class TaskProjectionCache:
    PENDING_TTL_SECONDS = 30

    def __init__(self, url: str, prefix: str, *, policy_digest: str,
                 failure_threshold: int = 5, circuit_seconds: int = 10,
                 terminal_status_ttl_seconds: int = 30*86400):
        self.redis = Redis.from_url(url, decode_responses=True, socket_connect_timeout=2,
                                    socket_timeout=2)
        self.prefix = prefix
        self.policy_digest = policy_digest
        self.failure_threshold = failure_threshold
        self.circuit_seconds = circuit_seconds
        self.terminal_status_ttl_seconds=terminal_status_ttl_seconds
        self._failures = 0
        self._open_until = 0.0

    def _before_io(self):
        if time.monotonic() < self._open_until:
            raise TaskProjectionCacheUnavailable("task_projection_redis_circuit_open")

    def _success(self):
        self._failures = 0
        self._open_until = 0.0

    def _failure(self, exc):
        self._failures += 1
        if self._failures >= self.failure_threshold:
            self._open_until = time.monotonic() + self.circuit_seconds
        raise TaskProjectionCacheUnavailable("task_projection_redis_unavailable") from exc

    def key(self, owner_id: str, task_id: str) -> str:
        return f"{self.prefix}task-projection:{owner_id}:{task_id}"

    def queue_key(self, identity: str) -> str:
        return f"{self.prefix}task-projection-queue:{identity}"

    def queue_valid_key(self) -> str:
        return self.prefix+"task-projection-queue-valid"

    def status_key(self,owner_id:str,task_id:str)->str:
        return f"{self.prefix}task-status:{owner_id}:{task_id}"

    async def initialize(self):
        self._before_io()
        try:
            await self.redis.ping()
            self._success()
        except (RedisError, TimeoutError) as exc:
            self._failure(exc)

    async def close(self):
        await self.redis.aclose()

    async def mark_queue_index_valid_if_empty(self, empty: bool):
        if not empty:return False
        self._before_io()
        try:
            result=bool(await self.redis.set(self.queue_valid_key(),"1",nx=True));self._success();return result
        except (RedisError,TimeoutError) as exc:
            self._failure(exc)

    async def read(self, owner_id: str, task_id: str, *, known_generation: int | None = None):
        key = self.key(owner_id, task_id)
        self._before_io()
        try:
            state, raw_generation, policy, queue_identity = await self.redis.hmget(
                key, "state", "generation", "policy_digest", "queue_identity")
            self._success()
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
            value=json.loads(body)
            if value.get("status")=="QUEUED" and value.get("queue") and queue_identity:
                valid,rank=await self.redis.pipeline().exists(self.queue_valid_key()).zrank(
                    self.queue_key(queue_identity),task_id).execute()
                queue=dict(value["queue"])
                queue["position"]=(int(rank)+1 if valid and rank is not None else None)
                queue["available"]=bool(valid and rank is not None)
                value["queue"]=queue
            self._success();return {"state":"ready", "generation":generation, "body":value}
        except (RedisError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
            self._failure(exc)

    async def read_statuses(self,owner_id:str,task_ids:list[str]):
        if not task_ids:return {}
        self._before_io()
        try:
            pipeline=self.redis.pipeline(transaction=False)
            for task_id in task_ids:
                pipeline.hmget(self.key(owner_id,task_id),
                    "state","generation","policy_digest","body")
            for task_id in task_ids:
                pipeline.hmget(self.status_key(owner_id,task_id),
                    "generation","status","updated_at")
            rows=await pipeline.execute();size=len(task_ids)
            projections,summaries=rows[:size],rows[size:];result={}
            for task_id,(state,generation,policy,body),summary in zip(
                    task_ids,projections,summaries):
                if state=="ready" and policy==self.policy_digest and body:
                    value=json.loads(body)
                    result[task_id]={"status":value.get("status",""),
                        "generation":int(generation or 0),"updated_at":value.get("updated_at")}
                elif summary[0] and summary[1]:
                    result[task_id]={"status":summary[1],"generation":int(summary[0]),
                        "updated_at":summary[2] or None}
            self._success();return result
        except (RedisError,TimeoutError,ValueError,json.JSONDecodeError) as exc:
            self._failure(exc)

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
        self._before_io()
        try:
            result=bool(await self.redis.eval(script, 1, key, str(generation),
                self.policy_digest, str(self.PENDING_TTL_SECONDS)));self._success();return result
        except (RedisError, TimeoutError) as exc:
            self._failure(exc)

    async def write(self, owner_id: str, task_id: str, generation: int, body: dict, *, ttl: int):
        key = self.key(owner_id, task_id)
        value=json.loads(json.dumps(body,ensure_ascii=False,default=str))
        queue=value.get("queue") or {}
        queue_identity=str(queue.pop("_index_key","") or "")
        queue_score=float(queue.pop("_index_score",0) or 0)
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), default=str)
        script = """
        local current = tonumber(redis.call('HGET', KEYS[1], 'generation') or '-1')
        local incoming = tonumber(ARGV[1])
        local status_current = tonumber(redis.call('HGET', KEYS[2], 'generation') or '-1')
        if current > incoming or status_current > incoming then return -1 end
        if status_current <= incoming then
          redis.call('HSET', KEYS[2], 'generation', ARGV[1], 'status', ARGV[9],
                     'updated_at', ARGV[10])
          redis.call('EXPIRE', KEYS[2], ARGV[11])
        end
        if current == incoming and redis.call('HGET', KEYS[1], 'state') == 'ready' then
          local body = redis.call('HGET', KEYS[1], 'body')
          if body ~= ARGV[3] then return -2 end
          redis.call('EXPIRE', KEYS[1], ARGV[4])
          return 0
        end
        local old_queue = redis.call('HGET', KEYS[1], 'queue_identity') or ''
        if old_queue ~= '' then redis.call('ZREM', ARGV[5] .. old_queue, ARGV[6]) end
        redis.call('HSET', KEYS[1], 'state', 'ready', 'generation', ARGV[1],
                   'policy_digest', ARGV[2], 'body', ARGV[3], 'queue_identity', ARGV[7])
        redis.call('EXPIRE', KEYS[1], ARGV[4])
        if ARGV[7] ~= '' then redis.call('ZADD', ARGV[5] .. ARGV[7], ARGV[8], ARGV[6]) end
        return 1
        """
        status_ttl=(self.terminal_status_ttl_seconds
            if value.get("status") in {"SUCCEEDED","FAILED","CANCELLED"} else ttl)
        self._before_io()
        try:
            result = int(await self.redis.eval(script, 2, key,self.status_key(owner_id,task_id),
                str(generation),
                self.policy_digest, encoded, str(ttl),
                self.prefix+"task-projection-queue:",task_id,queue_identity,str(queue_score),
                str(value.get("status") or ""),str(value.get("updated_at") or ""),str(status_ttl)))
            self._success()
        except (RedisError, TimeoutError) as exc:
            self._failure(exc)
        if result == -2:
            raise RuntimeError("task_projection_generation_collision")
        return result >= 0

    async def delete(self, owner_id: str, task_id: str):
        key=self.key(owner_id,task_id)
        script="""
        local queue = redis.call('HGET', KEYS[1], 'queue_identity') or ''
        if queue ~= '' then redis.call('ZREM', ARGV[1] .. queue, ARGV[2]) end
        return redis.call('DEL', KEYS[1], KEYS[2])
        """
        self._before_io()
        try:
            await self.redis.eval(script,2,key,self.status_key(owner_id,task_id),
                self.prefix+"task-projection-queue:",task_id);self._success()
        except (RedisError, TimeoutError) as exc:
            self._failure(exc)
