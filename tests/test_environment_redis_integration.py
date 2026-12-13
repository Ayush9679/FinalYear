"""Cross-worker environment cache verification using isolated real Redis."""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import httpx
import pytest
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from app.providers.environment_http import ProviderError
from app.schemas.environment import Column, Point, Provenance, Series
from app.services.environment import Environment

REDIS_URL = os.getenv("PHASE11_TEST_REDIS_URL")
pytestmark = [
    pytest.mark.redis_live,
    pytest.mark.skipif(not REDIS_URL, reason="Redis URL not configured"),
]


def sample_series(point: Point, product: str = "weather") -> Series:
    now = datetime.now(UTC)
    return Series(
        source=Provenance(
            provider="open_meteo",
            product=product,
            classification="FORECAST",
            attribution="Open-Meteo",
            retrieved_at=now,
            initialized_at=now,
        ),
        requested=point,
        source_point=point,
        temporal_resolution_seconds=3600,
        valid_times=[now + timedelta(hours=1)],
        lead_seconds=[3600],
        parameters={
            "temperature_2m": Column(
                unit="celsius", upstream_unit="°C", values=[22.0], quality_flags=[]
            )
        },
    )


@pytest.mark.asyncio
async def test_two_workers_share_validated_cache_and_distinguish_keys(settings):
    redis_a = Redis.from_url(REDIS_URL)
    redis_b = Redis.from_url(REDIS_URL)
    async with httpx.AsyncClient() as client_a, httpx.AsyncClient() as client_b:
        a, b = Environment(client_a, settings, redis_a), Environment(client_b, settings, redis_b)
        point = Point(latitude=10 + uuid4().int % 1_000_000_000 / 1_000_000_000, longitude=20.123)
        calls = 0

        async def load(product, points, *, current, hours):
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.2)
            return (sample_series(points[0], product),)

        a.meteo.series = load
        b.meteo.series = load
        try:
            first, second = await asyncio.gather(
                a.series("weather", point, current=False, hours=4),
                b.series("weather", point, current=False, hours=4),
            )
            assert calls == 1
            assert first.cache in {"hit", "miss"}
            assert second.cache in {"hit", "miss"}
            assert "miss" in {first.cache, second.cache}
            assert first.data.model_dump_json() == second.data.model_dump_json()

            await b.series("weather", point, current=False, hours=5)
            assert calls == 2

            key = ("weather", point.latitude, point.longitude, False, 6)
            original = await a._shared_series(
                key, 60, lambda: asyncio.sleep(0, result=sample_series(point))
            )
            stale = await b._shared_series(
                key,
                0,
                lambda: _raise_provider_error(),
            )
            assert original.data.model_dump_json() == stale.data.model_dump_json()
            assert stale.freshness == "stale"

            short_settings = settings.model_copy(update={"ENVIRONMENT_MAX_STALE_SECONDS": 0})
            short = Environment(client_a, short_settings, redis_a)
            expiring_key = ("weather", point.latitude, point.longitude, False, 7)
            count = 0

            async def expiring_load():
                nonlocal count
                count += 1
                return sample_series(point)

            await short._shared_series(expiring_key, 1, expiring_load)
            await asyncio.sleep(1.2)
            await short._shared_series(expiring_key, 1, expiring_load)
            assert count == 2
            await short.cache.close()
        finally:
            await a.cache.close()
            await b.cache.close()
            test_keys = []
            for cache_tuple in (
                ("weather", point.latitude, point.longitude, False, 4),
                ("weather", point.latitude, point.longitude, False, 5),
                ("weather", point.latitude, point.longitude, False, 6),
                ("weather", point.latitude, point.longitude, False, 7),
            ):
                digest = sha256(
                    json.dumps(["open_meteo", 1, *cache_tuple], separators=(",", ":")).encode()
                ).hexdigest()
                test_keys.append(f"econav:environment:v1:{digest}")
                test_keys.append(f"econav:environment:v1:{digest}:lock")
            keys = [key for key in test_keys if await redis_a.exists(key)]
            if keys:
                await redis_a.delete(*keys)
            await redis_a.aclose()
            await redis_b.aclose()


async def _raise_provider_error():
    raise ProviderError("PROVIDER_UNAVAILABLE", transient=True)


@pytest.mark.asyncio
async def test_redis_outage_uses_bounded_worker_local_cache(settings):
    class OfflineRedis:
        async def get(self, _key):
            raise RedisConnectionError("synthetic outage")

    async with httpx.AsyncClient() as client:
        environment = Environment(client, settings, OfflineRedis())
        point = Point(latitude=11.123, longitude=21.234)
        calls = 0

        async def load(product, points, *, current, hours):
            nonlocal calls
            calls += 1
            return (sample_series(points[0], product),)

        environment.meteo.series = load
        first = await environment.series("weather", point, current=False, hours=4)
        second = await environment.series("weather", point, current=False, hours=4)
        assert calls == 1
        assert first.cache == "miss"
        assert second.cache == "hit"
        await environment.cache.close()
