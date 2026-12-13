"""Bounded Render Cron Job entry point for the current environmental snapshot."""

import argparse
import asyncio
from pathlib import Path

from redis.asyncio import Redis

from app.core.config import get_settings
from app.services.risk.refresh import run_with_refresh_lock
from scripts.generate_risk_snapshot import run


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--study-area", default="connaught-place")
    parser.add_argument("--request-budget", type=int, choices=(1, 2), default=2)
    parser.add_argument("--grid-size", type=int, choices=(50, 100, 250))
    parser.add_argument("--output", type=Path, default=Path("data/raw/risk"))
    return parser.parse_args()


async def main() -> None:
    args = arguments()
    settings = get_settings()
    if settings.ENVIRONMENT not in {"staging", "development"}:
        raise RuntimeError("Snapshot refresh is restricted to staging/development targets.")
    if settings.REDIS_URL is None:
        raise RuntimeError("REDIS_URL is required for automatic snapshot refresh.")
    redis = Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=False)
    try:
        result = await run_with_refresh_lock(
            redis,
            "econav:risk:refresh:connaught-place",
            max(300, settings.RISK_MAX_SNAPSHOT_AGE_SECONDS),
            lambda: run(
                argparse.Namespace(
                    study_area=args.study_area,
                    dataset=None,
                    mode="current",
                    at=None,
                    historical_source="archive",
                    run=None,
                    grid_size=args.grid_size,
                    algorithm="ehes-baseline-v1",
                    weights=None,
                    request_budget=args.request_budget,
                    persist=True,
                    dry_run=False,
                    output=args.output,
                )
            ),
        )
        if result is None:
            print("Snapshot refresh skipped: another refresh holds the distributed lock.")
    finally:
        await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main())
