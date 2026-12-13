"""Seed synthetic, short-lived forecast series in the local shared Redis cache."""

import argparse
import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
from redis.asyncio import Redis

from app.core.config import Settings
from app.schemas.environment import Column, Point, Provenance, Series
from app.services.environment import Environment


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latitude", type=float, default=28.6328)
    parser.add_argument("--longitude", type=float, default=77.2197)
    return parser.parse_args()


async def seed_point(point: Point, redis_url: str = "redis://127.0.0.1:6379/0") -> None:
    settings = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://econav:unused@protected-placeholder.invalid/econav?sslmode=verify-full",
        MIGRATION_DATABASE_URL="postgresql://econav:local-only-phase11@postgis:5432/phase11_workload?sslmode=disable",
        JWT_SECRET_KEY="3f1d7c4a9b2e6d8f0a1c5e7b9d3f6a2c4e8b1d5f7a9c3e6b0d2f4a8c1e5b7d9f",
    )
    redis = Redis.from_url(redis_url, decode_responses=False)
    try:
        async with httpx.AsyncClient() as client:
            environment = Environment(client, settings, redis=redis)

            async def fake_series(product, points, *, current, hours):
                now = datetime.now(UTC)
                start = now.replace(minute=0, second=0, microsecond=0)
                times = [start + timedelta(hours=index) for index in range(hours + 2)]
                values = {
                    "weather": {
                        "temperature_2m": [25.0] * len(times),
                        "relative_humidity_2m": [50.0] * len(times),
                        "shortwave_radiation": [100.0] * len(times),
                    },
                    "air_quality": {
                        "pm2_5": [8.0] * len(times),
                        "pm10": [12.0] * len(times),
                    },
                }[product]
                source = Provenance(
                    provider="open_meteo",
                    product=product,
                    classification="FORECAST",
                    attribution="Synthetic Phase 11 load fixture; not provider data",
                    retrieved_at=now,
                    initialized_at=start,
                    quality_flags=["synthetic_load_fixture"],
                )
                series = Series(
                    source=source,
                    requested=points[0],
                    source_point=points[0],
                    temporal_resolution_seconds=3600,
                    valid_times=times,
                    lead_seconds=[int((stamp - start).total_seconds()) for stamp in times],
                    parameters={
                        name: Column(
                            unit="synthetic",
                            upstream_unit="synthetic",
                            values=values_list,
                            quality_flags=["synthetic_load_fixture"],
                        )
                        for name, values_list in values.items()
                    },
                )
                return (series,)

            environment.meteo.series = fake_series
            for horizon in (4, 24):
                for product in ("weather", "air_quality"):
                    await environment.series(product, point, current=False, hours=horizon)
            await environment.cache.close()
    finally:
        await redis.aclose()


async def main():
    args = parse_args()
    await seed_point(Point(latitude=args.latitude, longitude=args.longitude))
    print(
        json.dumps(
            {
                "cache_fixture": "synthetic_only",
                "provider_contacted": False,
                "products": ["weather", "air_quality"],
                "horizons_hours": [4, 24],
                "expires_with_cache_policy": True,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
