import argparse
import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

import httpx
from shapely import from_wkb
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import make_engine
from app.repositories.risk import (
    existing_or_claim,
    export_records,
    geospatial_input,
    graph_edges,
    persist_snapshot,
)
from app.schemas.environment import Point, parse_time
from app.services.environment import Environment
from app.services.risk.background import fetch_background
from app.services.risk.scoring import ALGORITHM, Weights
from app.services.risk.snapshot import build_snapshot, identity
from scripts.export_risk_dataset import write_exports


def parse_args():
    parser = argparse.ArgumentParser(
        description="Generate one bounded environmental exposure snapshot."
    )
    parser.add_argument("--study-area", default="connaught-place")
    parser.add_argument("--dataset")
    parser.add_argument("--mode", choices=("current", "forecast", "historical"), default="current")
    parser.add_argument("--at", type=parse_time)
    parser.add_argument(
        "--historical-source",
        choices=("archive", "historical_forecast", "single_run"),
        default="archive",
    )
    parser.add_argument("--run", type=parse_time)
    parser.add_argument("--grid-size", type=int, choices=(50, 100, 250))
    parser.add_argument("--algorithm", choices=(ALGORITHM,), default=ALGORITHM)
    parser.add_argument("--weights", type=float, nargs=3, metavar=("THERMAL", "SOLAR", "GEOGRAPHY"))
    parser.add_argument("--request-budget", type=int, choices=(1, 2), default=2)
    parser.add_argument("--persist", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("data/raw/risk"))
    return parser.parse_args()


def attach_geometry(edges):
    return [row | {"geometry": from_wkb(bytes(row["wkb"]))} for row in edges]


async def run(args):
    settings = get_settings()
    target = settings.migration_database_url()
    if not settings.RISK_ENGINE_ENABLED or not re.fullmatch(
        r"[a-z0-9][a-z0-9-]{0,63}", args.study_area
    ):
        raise ValueError("Invalid study or risk settings.")
    if args.dataset and not re.fullmatch("[a-f0-9]{64}", args.dataset):
        raise ValueError("Invalid dataset fingerprint.")
    if args.mode != "current" and args.at is None:
        raise ValueError("Forecast and historical modes require --at.")
    if args.run and (args.mode != "historical" or args.historical_source != "single_run"):
        raise ValueError("Run initialization belongs to historical Single Runs requests.")
    now = datetime.now(UTC)
    if (args.mode in {"current", "forecast"} and args.request_budget < 2) or (
        args.mode == "historical" and args.historical_source == "single_run" and args.run is None
    ):
        raise ValueError("Insufficient request budget or missing historical run.")
    requested = args.at or now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0)
    requested = requested.astimezone(UTC)
    size = args.grid_size or settings.RISK_DEFAULT_GRID_SIZE_METERS
    weights = (
        Weights(**dict(zip(("thermal", "solar", "geography"), args.weights, strict=True)))
        if args.weights
        else Weights(
            thermal=settings.RISK_THERMAL_WEIGHT,
            solar=settings.RISK_SOLAR_WEIGHT,
            geography=settings.RISK_GEOGRAPHY_WEIGHT,
        )
    )
    if args.dry_run:
        print(
            json.dumps(
                {
                    "mode": args.mode,
                    "requested_at": requested.isoformat(),
                    "grid_size_m": size,
                    "maximum_upstream_requests": args.request_budget,
                    "weights": weights.model_dump(),
                }
            )
        )
        return
    engine = make_engine(settings, target)
    sessions = async_sessionmaker(engine)
    try:
        async with sessions() as db:
            geo = await geospatial_input(db, args.study_area, args.dataset)
            if geo is None:
                raise ValueError("Study dataset is unavailable.")
        manifest = geo["manifest"]
        boundary = from_wkb(bytes(geo["boundary_wkb"]))
        representative = boundary.representative_point()
        config = settings.model_copy(update={"ENVIRONMENT_MAX_RETRIES": 0})
        async with httpx.AsyncClient() as http:
            environment = Environment(http, config)
            try:
                sources = await fetch_background(
                    environment,
                    Point(latitude=representative.y, longitude=representative.x),
                    args.mode,
                    requested,
                    args.request_budget,
                    historical_product=args.historical_source,
                    run=args.run,
                )
            finally:
                await environment.cache.close()
        fingerprint = identity(manifest, sources, args.mode, requested, size, weights)
        inserted = False
        compute_seconds = persist_seconds = 0.0
        async with asyncio.timeout(150), sessions.begin() as db:
            prior = (
                await existing_or_claim(db, manifest["version"], fingerprint)
                if args.persist
                else None
            )
            if prior:
                snapshot = prior
                roads, grid = await export_records(db, fingerprint)
            else:
                edges = await graph_edges(db, manifest["version"])
                started = perf_counter()
                snapshot, roads, grid = await asyncio.to_thread(
                    build_snapshot,
                    manifest,
                    boundary,
                    attach_geometry(edges),
                    sources,
                    args.mode,
                    requested,
                    size,
                    weights,
                    settings.RISK_MAX_GRID_CELLS,
                )
                compute_seconds = perf_counter() - started
                if args.persist:
                    started = perf_counter()
                    await persist_snapshot(db, snapshot, roads, grid)
                    inserted = True
        if inserted:
            persist_seconds = perf_counter() - started
        destination = await asyncio.to_thread(write_exports, args.output, snapshot, roads, grid)
        print(
            json.dumps(
                {
                    "snapshot": snapshot["id"],
                    "inserted": inserted,
                    "reused": prior is not None,
                    "compute_seconds": round(compute_seconds, 3),
                    "persist_seconds": round(persist_seconds, 3),
                    "summary": snapshot["summary"],
                    "output": str(destination),
                }
            )
        )
    finally:
        await engine.dispose()


def main():
    try:
        asyncio.run(run(parse_args()))
    except (ValueError, RuntimeError, OSError, SQLAlchemyError) as exc:
        if (
            isinstance(exc, ValueError)
            and str(exc) == "No temporally valid environmental background was returned."
        ):
            raise SystemExit(str(exc)) from None
        raise SystemExit(
            f"Snapshot generation failed ({type(exc).__name__}). Check configuration, source availability and target."
        ) from None


if __name__ == "__main__":
    main()
