from __future__ import annotations

import hashlib
import hmac
import re
import secrets


COOKIE = "sandbox_harness_session"
IDENTITY = re.compile(r"^[a-f0-9]{64}$")


class Sessions:
    def __init__(self, secret: str):
        self.secret = hashlib.sha256(secret.encode()).digest()

    def sign(self, identity: str) -> str:
        signature = hmac.new(self.secret, identity.encode(), hashlib.sha256).hexdigest()
        return identity + "." + signature

    def resolve(self, token: str | None) -> tuple[str, str, bool]:
        token = token or ""
        if "." in token:
            identity, signature = token.rsplit(".", 1)
            if IDENTITY.fullmatch(identity) and hmac.compare_digest(self.sign(identity), token):
                return hashlib.sha256(identity.encode()).hexdigest(), token, False
        identity = secrets.token_hex(32)
        return hashlib.sha256(identity.encode()).hexdigest(), self.sign(identity), True


class LoginWindow:
    """Reserve attempts before password verification across all API replicas."""

    _RESERVE = """
local clock=redis.call('TIME')
local now=tonumber(clock[1])*1000000+tonumber(clock[2])
local cutoff=now-300000000
redis.call('ZREMRANGEBYSCORE',KEYS[1],'-inf',cutoff)
redis.call('ZREMRANGEBYSCORE',KEYS[2],'-inf',cutoff)
if redis.call('ZCARD',KEYS[2]) >= 5 then return 0 end
if redis.call('ZCARD',KEYS[1]) >= 10000 and not redis.call('ZSCORE',KEYS[1],ARGV[1]) then return 0 end
redis.call('ZADD',KEYS[1],now,ARGV[1])
redis.call('ZADD',KEYS[2],now,ARGV[2])
redis.call('EXPIRE',KEYS[1],301)
redis.call('EXPIRE',KEYS[2],301)
return 1
"""
    _SUCCESS = """
local score=redis.call('ZSCORE',KEYS[2],ARGV[2])
if score then redis.call('ZREMRANGEBYSCORE',KEYS[2],'-inf',score) end
if redis.call('ZCARD',KEYS[2]) == 0 then redis.call('ZREM',KEYS[1],ARGV[1]) end
return 1
"""

    def __init__(self, events, *, single_process=False):
        self.redis=events.redis if events else None
        self.prefix=events.prefix+"{login}:" if events else ""
        self.local={} if single_process and not events else None

    async def _run(self, script, identity, ticket):
        import asyncio
        import time
        from fastapi import HTTPException
        from redis.exceptions import RedisError
        if self.redis is not None:
            try:
                async with asyncio.timeout(1):
                    return await self.redis.eval(script,2,self.prefix+"index",
                        self.prefix+identity,identity,ticket)
            except (RedisError,TimeoutError):
                raise HTTPException(503,"login_limit_unavailable") from None
        if self.local is None:
            raise HTTPException(503,"login_limit_unavailable")
        now=time.monotonic()
        rows=self.local.get(identity,[])
        if script==self._SUCCESS:
            for i,(_,token) in enumerate(rows):
                if token==ticket:
                    del rows[:i+1]
                    break
            if not rows:self.local.pop(identity,None)
            return True
        if len(self.local)>=10000:
            self.local={key:v for key,v in self.local.items() if v and v[-1][0]>now-300}
            if identity not in self.local and len(self.local)>=10000:return False
        rows=[pair for pair in rows if pair[0]>now-300]
        if len(rows)>=5:return False
        self.local[identity]=rows+[(now,ticket)]
        return True

    async def reserve(self, identity):
        ticket=secrets.token_hex(16)
        return ticket if await self._run(self._RESERVE,identity,ticket) else None

    async def success(self, identity, ticket):
        await self._run(self._SUCCESS,identity,ticket)
