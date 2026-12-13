from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from app.core.exceptions import AppError
from app.core.rate_limit import AuthRateLimiter


def request_for(peer="198.51.100.7"):
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "query_string": b"",
            "server": ("test", 80),
            "scheme": "http",
            "client": (peer, 1234),
            "http_version": "1.1",
        }
    )


@pytest.mark.asyncio
async def test_redis_limiter_uses_atomic_counter_and_shared_key():
    redis = AsyncMock()
    redis.eval.return_value = [3, 45_000]
    limiter = AuthRateLimiter(redis, "test:limits", message="Too many requests.")

    with pytest.raises(AppError) as exc:
        await limiter.check(request_for(), "login", 2)

    assert exc.value.status == 429
    assert exc.value.headers == {"Retry-After": "45"}
    redis.eval.assert_awaited_once_with(
        limiter._SCRIPT, 1, "test:limits:login:198.51.100.7", 60_000
    )


@pytest.mark.asyncio
async def test_redis_failure_fails_closed():
    from redis.exceptions import ConnectionError

    redis = AsyncMock()
    redis.eval.side_effect = ConnectionError("not exposed")
    limiter = AuthRateLimiter(redis, "test:limits", message="Too many requests.")

    with pytest.raises(AppError) as exc:
        await limiter.check(request_for(), "login", 2)

    assert exc.value.status == 503
    assert "not exposed" not in str(exc.value)
