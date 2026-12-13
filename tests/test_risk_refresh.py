import asyncio

import pytest

from app.services.risk.refresh import run_with_refresh_lock


class FakeRedis:
    def __init__(self):
        self.value = None
        self.released = False

    async def set(self, key, value, nx, ex):
        if self.value is not None:
            return False
        self.value = value
        return True

    async def eval(self, script, count, key, value):
        self.released = self.value == value
        if self.released:
            self.value = None
        return 1


@pytest.mark.asyncio
async def test_refresh_lock_runs_once_and_releases():
    redis = FakeRedis()
    calls = 0

    async def refresh():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        return "snapshot"

    assert await run_with_refresh_lock(redis, "lock", 300, refresh) == "snapshot"
    assert await run_with_refresh_lock(redis, "lock", 300, refresh) == "snapshot"
    assert calls == 2 and redis.released


@pytest.mark.asyncio
async def test_refresh_lock_skips_existing_lease():
    redis = FakeRedis()
    await redis.set("lock", "other", nx=True, ex=300)
    called = False

    async def refresh():
        nonlocal called
        called = True

    assert await run_with_refresh_lock(redis, "lock", 300, refresh) is None
    assert not called
