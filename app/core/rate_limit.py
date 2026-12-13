from math import ceil
from time import monotonic

from fastapi import Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.exceptions import AppError


class AuthRateLimiter:
    """Atomic Redis fixed windows; bounded process-local windows only in development."""

    _SCRIPT = """
local n = redis.call('INCR', KEYS[1])
if n == 1 then redis.call('PEXPIRE', KEYS[1], ARGV[1]) end
return {n, redis.call('PTTL', KEYS[1])}
"""

    def __init__(self, redis: Redis | None, prefix: str, *, message: str) -> None:
        self.redis, self.prefix, self.message = redis, prefix, message
        self.window = 60.0
        self.reset = monotonic() + self.window
        self.counts: dict[tuple[str, str], int] = {}

    async def check(self, request: Request, action: str, limit: int) -> None:
        peer = request.client.host if request.client else "unknown"
        if self.redis is not None:
            key = f"{self.prefix}:{action}:{peer}"
            try:
                count, ttl = await self.redis.eval(self._SCRIPT, 1, key, 60_000)
            except RedisError:
                raise AppError(
                    503, "RATE_LIMITER_UNAVAILABLE", "Service temporarily unavailable."
                ) from None
            if int(count) > limit:
                raise AppError(
                    429,
                    "RATE_LIMITED",
                    self.message,
                    headers={"Retry-After": str(max(1, ceil(int(ttl) / 1000)))},
                )
            return

        now = monotonic()
        if now >= self.reset:
            self.counts.clear()
            self.reset = now + self.window
        key = action, peer
        count = self.counts.get(key, 0)
        if count >= limit or (key not in self.counts and len(self.counts) >= 4096):
            raise AppError(
                429,
                "RATE_LIMITED",
                self.message,
                headers={"Retry-After": str(ceil(self.reset - now))},
            )
        self.counts[key] = count + 1


def limit_auth(action: str, limit: int):
    async def check(request: Request) -> None:
        await request.app.state.auth_limits.check(request, action, limit)

    return check
