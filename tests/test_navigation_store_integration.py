"""Real Redis cross-worker navigation store checks (opt in with PHASE11_TEST_REDIS_URL)."""

import asyncio
import os
from uuid import UUID, uuid4

import pytest
from redis.asyncio import Redis

from app.core.exceptions import AppError
from app.schemas.environment import Point
from app.schemas.navigation import Start
from app.services.navigation import Navigation

REDIS_URL = os.getenv("PHASE11_TEST_REDIS_URL")
pytestmark = [
    pytest.mark.redis_live,
    pytest.mark.skipif(not REDIS_URL, reason="Redis URL not configured"),
]


class FakeRouting:
    async def pura(self, request, _saved):
        return {
            "route": {
                "geometry": {"type": "LineString", "coordinates": [[77.59, 12.97], [77.60, 12.98]]},
                "distance_m": 1500.0,
                "uncertainty": {"classification": "synthetic_test"},
                "traversals": [],
            }
        }


def journey():
    return Start(
        origin=Point(latitude=12.97, longitude=77.59),
        destination=Point(latitude=12.98, longitude=77.60),
        study_area="redis-integration-test",
    )


@pytest.mark.asyncio
async def test_two_navigation_workers_share_and_fence_state(settings):
    redis_a = Redis.from_url(REDIS_URL, decode_responses=False)
    redis_b = Redis.from_url(REDIS_URL, decode_responses=False)
    prefix = f"phase11:test:{uuid4()}"
    settings = settings.model_copy(update={"NAVIGATION_REDIS_PREFIX": prefix})
    worker_a = Navigation(FakeRouting(), settings, redis=redis_a)
    worker_b = Navigation(FakeRouting(), settings, redis=redis_b)
    state = await worker_a.start(journey())
    ident, token = state["session_id"], state["session_access_token"]
    stored = await redis_a.get(worker_a._session_key(UUID(ident)))
    assert token.encode() not in stored

    try:
        with pytest.raises(AppError) as wrong_owner:
            async with worker_b.transaction(ident, None, "incorrect-token"):
                pass
        assert wrong_owner.value.status == 404

        async with worker_a.transaction(ident, None, token):
            with pytest.raises(AppError) as busy:
                async with worker_b.transaction(ident, None, token, wait_on_busy=False):
                    pass
        assert busy.value.status == 409

        async with worker_b.transaction(ident, None, token):
            created = worker_b.state(ident, None, token)
        assert created["status"] == "ACTIVE"
        assert created["route_revision"] == 1

        async def pause(worker):
            async with worker.transaction(ident, None, token):
                return await worker.transition(ident, None, token, "PAUSED")

        results = await asyncio.gather(pause(worker_a), pause(worker_b), return_exceptions=True)
        assert sum(isinstance(item, dict) for item in results) == 1
        assert sum(isinstance(item, AppError) and item.status == 409 for item in results) == 1

        async with worker_a.transaction(ident, None, token):
            paused = worker_a.state(ident, None, token)
        assert paused["status"] == "PAUSED"
        assert paused["state_revision"] == 2
        assert await redis_a.ttl(worker_a._session_key(UUID(ident))) <= 1800

        async with worker_b.transaction(ident, None, token):
            await worker_b.transition(ident, None, token, "CANCELLED")
        with pytest.raises(AppError) as terminal:
            async with worker_a.transaction(ident, None, token):
                await worker_a.transition(ident, None, token, "ACTIVE")
        assert terminal.value.status == 409
        async with worker_a.transaction(ident, None, token):
            assert worker_a.state(ident, None, token)["status"] == "CANCELLED"
    finally:
        await redis_a.delete(worker_a._session_key(UUID(ident)))
        await redis_a.zrem(worker_a._active_key(), ident)
        await redis_a.aclose()
        await redis_b.aclose()


@pytest.mark.asyncio
async def test_idle_expiry_cannot_resurrect_navigation(settings):
    redis = Redis.from_url(REDIS_URL, decode_responses=False)
    settings = settings.model_copy(
        update={
            "NAVIGATION_REDIS_PREFIX": f"phase11:test-expiry:{uuid4()}",
            "NAVIGATION_SESSION_IDLE_SECONDS": 1,
            "NAVIGATION_SESSION_MAX_LIFETIME_SECONDS": 3600,
        }
    )
    worker = Navigation(FakeRouting(), settings, redis=redis)
    state = await worker.start(journey())
    ident, token = UUID(state["session_id"]), state["session_access_token"]
    try:
        await asyncio.sleep(1.1)
        with pytest.raises(AppError) as expired:
            async with worker.transaction(ident, None, token):
                pass
        assert expired.value.status == 404
        assert await redis.get(worker._session_key(ident)) is None
    finally:
        await redis.delete(worker._session_key(ident))
        await redis.zrem(worker._active_key(), str(ident))
        await redis.aclose()
