from collections.abc import Awaitable, Callable
from secrets import token_urlsafe

from redis.asyncio import Redis
from redis.exceptions import RedisError


_RELEASE = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end"


async def run_with_refresh_lock[T](
    redis: Redis | None,
    key: str,
    ttl_seconds: int,
    operation: Callable[[], Awaitable[T]],
) -> T | None:
    """Run one refresh while preventing duplicate work across Render workers/jobs."""
    if redis is None:
        raise RuntimeError("Redis is required for automatic snapshot refresh locking.")
    lease = token_urlsafe(24)
    try:
        acquired = await redis.set(key, lease, nx=True, ex=ttl_seconds)
    except RedisError as exc:
        raise RuntimeError("Redis is unavailable for snapshot refresh locking.") from exc
    if not acquired:
        return None
    try:
        return await operation()
    finally:
        try:
            await redis.eval(_RELEASE, 1, key, lease)
        except RedisError:
            pass
