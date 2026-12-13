import argparse
import asyncio
from collections import Counter
from csv import DictWriter
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import anyio
import httpx
from sqlalchemy import text

from app.ai.dataset import (
    ONLINE_FEATURES,
    TRAINABLE,
    ExtraFeature,
    Gates,
    Observation,
    RunPublication,
    Sample,
    build,
    digest,
    readiness,
)
from app.ai.registry import read_json, save, transition, write_json
from app.ai.spatial import station_context
from app.core.config import get_settings
from app.core.database import make_engine
from app.providers.environment_http import EnvironmentalHTTP
from app.providers.open_meteo import OpenMeteo
from app.providers.research_data import archive_day, openaq_history
from app.providers.satellite import chip, scenes
from app.schemas.environment import Point, Series

OUT = Path("data/raw/phase7")


async def audit(output):
    cfg = get_settings()
    engine = make_engine(cfg, cfg.migration_database_url())
    try:
        async with engine.begin() as db:
            await db.execute(text("SET TRANSACTION READ ONLY"))
            totals = {
                table: await db.scalar(text("SELECT count(*) FROM " + table))
                for table in (
                    "environmental_datasets",
                    "risk_snapshots",
                    "road_edge_exposures",
                    "pedestrian_edges",
                )
            }
            sources = (
                (
                    await db.execute(
                        text("""
                SELECT provider, product, classification, count(*) AS records,
                       min(first_valid_at) AS first_valid, max(last_valid_at) AS last_valid
                FROM environmental_datasets GROUP BY 1,2,3
            """)
                    )
                )
                .mappings()
                .all()
            )
        report = {
            "database": totals,
            "environmental_sources": [
                {
                    key: value.isoformat() if isinstance(value, datetime) else value
                    for key, value in row.items()
                }
                for row in sources
            ],
            "openaq_v3_configured": bool(cfg.OPENAQ_ENABLED and cfg.OPENAQ_API_KEY),
            "independent_observed_dataset_records": sum(
                row["records"] for row in sources if row["classification"] == "OBSERVED"
            ),
            "limitations": [
                "ERA5, operational forecasts, EHES, and CAMS edge copies are not independent labels."
            ],
        }
        write_json(output, report)
        print(report)
    finally:
        await engine.dispose()


async def geographic_context(args):
    cfg = get_settings()
    engine = make_engine(cfg, cfg.migration_database_url())
    try:
        async with engine.begin() as db:
            await db.execute(text("SET TRANSACTION READ ONLY"))
            features = await station_context(
                db, args.dataset, Point(latitude=args.lat, longitude=args.lon), args.radius
            )
        if not features:
            raise ValueError("Unknown geographic dataset.")
        write_json(
            args.output,
            {
                args.station: {
                    name: value.model_dump(mode="json") for name, value in features.items()
                }
            },
        )
        print({name: value.value for name, value in features.items()})
    finally:
        await engine.dispose()


async def collect(args):
    if not 0 <= (args.end - args.start).days < 7 or args.end >= datetime.now(UTC).date():
        raise ValueError("Specify between one and seven past UTC dates.")
    settings = get_settings()
    observations = []
    sources = []
    forecasts = {}
    async with httpx.AsyncClient() as client:
        if args.sensor:
            observations = await openaq_history(
                client,
                settings,
                args.station,
                args.sensor,
                datetime.combine(args.start, time.min, UTC),
                datetime.combine(args.end + timedelta(days=1), time.min, UTC),
                args.pages,
            )
            sources = [{"openaq_v3_station": args.station, "sensor": args.sensor}]
        else:
            for i in range((args.end - args.start).days + 1):
                day = args.start + timedelta(days=i)
                try:
                    rows, metadata = await archive_day(client, args.station, day)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code != 404:
                        raise
                    sources.append({"day": day.isoformat(), "status": "archive_day_not_found"})
                    continue
                observations.extend(rows)
                sources.append(metadata)
        transport = EnvironmentalHTTP(
            client, settings.model_copy(update={"ENVIRONMENT_MAX_RETRIES": 0})
        )
        meteo = OpenMeteo(transport)
        if observations and args.with_forecast:
            station_id = observations[0].station
            coordinates = observations[0].point
            times = sorted({item.observed_at.date() for item in observations})
            # One archived run at 00 UTC on the preceding day per valid day.
            forecasts[station_id] = []
            for day in times[:8]:
                run = datetime.combine(day - timedelta(days=1), time.min, UTC)
                (series,) = await meteo.series(
                    "single_run",
                    [coordinates],
                    run=run,
                    variables=(
                        "temperature_2m",
                        "relative_humidity_2m",
                        "wind_speed_10m",
                        "surface_pressure",
                    ),
                )
                forecasts[station_id].append(series.model_dump(mode="json"))
        if args.with_reanalysis:
            point = (
                observations[0].point
                if observations
                else Point(latitude=28.6328, longitude=77.2197)
            )
            (reference,) = await meteo.series(
                "archive",
                [point],
                start=args.start,
                end=args.end,
                variables=("temperature_2m", "relative_humidity_2m"),
            )
        else:
            reference = None
    data = {
        "observations": [row.model_dump(mode="json") for row in observations],
        "forecasts": forecasts,
        "sources": sources,
        "reference_only_reanalysis": reference.model_dump(mode="json") if reference else None,
    }
    write_json(args.output, data)
    print(
        {
            "observations": len(observations),
            "target_counts": dict(Counter(row.target for row in observations)),
            "stations": len({row.station for row in observations}),
            "runs": sum(map(len, forecasts.values())),
            "reanalysis_valid_times": len(reference.valid_times) if reference else 0,
        }
    )


def construct(args):
    observations = []
    forecasts = {}
    for path in args.input:
        record = read_json(path, 24_000_000)
        observations.extend(Observation.model_validate(item) for item in record["observations"])
        for station, series in record["forecasts"].items():
            forecasts.setdefault(station, []).extend(Series.model_validate(item) for item in series)
    extras = {
        station: {name: ExtraFeature.model_validate(feature) for name, feature in fields.items()}
        for station, fields in (read_json(args.features).items() if args.features else [])
    }
    evidence = [
        RunPublication.model_validate(record)
        for record in (read_json(args.publications) if args.publications else [])
    ]
    publications = {(record.model, record.initialized_at): record for record in evidence}
    if len(publications) != len(evidence):
        raise ValueError("Publication evidence must identify each source run once.")
    rows, exclusions = build(observations, forecasts, args.target, extras, publications)
    data = [row.model_dump(mode="json") for row in rows]
    summary = readiness(rows, Gates()) | {
        "fingerprint": digest(data),
        "rejections": exclusions,
        "independent_source_rows": sum(
            item.source != "synthetic_test" and item.target == args.target for item in observations
        ),
    }
    write_json(args.output, {"samples": data, "readiness": summary})
    features = sorted({name for row in rows for name in row.features})
    with args.output.with_suffix(".csv").open("w", encoding="utf-8", newline="") as file:
        writer = DictWriter(
            file,
            fieldnames=[
                "sample_id",
                "target",
                "value",
                "unit",
                "station",
                "sensor",
                "latitude",
                "longitude",
                "valid_at",
                "initialized_at",
                "observation_source",
                "feature_group",
                *(f"feature_{name}" for name in features),
            ],
        )
        writer.writeheader()
        for row in rows:
            obs = row.observation
            writer.writerow(
                {
                    "sample_id": row.id,
                    "target": obs.target,
                    "value": obs.value,
                    "unit": obs.unit,
                    "station": obs.station,
                    "sensor": obs.sensor,
                    "latitude": obs.point.latitude,
                    "longitude": obs.point.longitude,
                    "valid_at": row.valid_at.isoformat(),
                    "initialized_at": row.initialized_at.isoformat(),
                    "observation_source": obs.source,
                    "feature_group": row.feature_group,
                    **{f"feature_{name}": value for name, value in row.features.items()},
                }
            )
    print(summary)


def fit(args):
    from app.ai.training import train

    value = read_json(args.dataset, 32_000_000)
    rows = [Sample.model_validate(item) for item in value["samples"]]
    gates = Gates.model_validate(read_json(args.gates)) if args.gates else Gates()
    report = readiness(rows, gates)
    if report["synthetic"] or report["blockers"]:
        write_json(args.report, report | {"status": "blocked"})
        print(report)
        return
    config = get_settings()
    try:
        card, predictions = train(
            rows,
            gates,
            seed=args.seed,
            coverage=args.coverage or config.ML_DEFAULT_INTERVAL_COVERAGE,
            tree_count=args.trees,
            depth=args.depth,
            ridge_alpha=args.alpha,
            features=tuple(args.features.split(",")) if args.features else ONLINE_FEATURES,
            candidates=tuple(args.model) if args.model else ("ridge", "random_forest"),
        )
    except ValueError as error:
        write_json(args.report, report | {"status": "blocked", "reason": str(error)})
        print(str(error))
        return
    identifier = save(config.ML_MODEL_DIRECTORY, card, predictions)
    write_json(
        args.report,
        {
            "model_id": identifier,
            "status": "evaluated" if card["eligible_for_approval"] else "rejected",
            "blockers": card["approval_blockers"],
        },
    )
    print(identifier)


async def satellite(args):
    options = await scenes(args.bbox, args.start, args.end)
    if not options:
        raise ValueError("No Sentinel-2 scene matched the bounded catalog query.")
    result = min(
        options, key=lambda item: (item["properties"].get("eo:cloud_cover", 100), item["id"])
    )
    metadata = {
        "scene_id": result["id"],
        "acquired_at": result["properties"]["datetime"],
        "cloud_cover_pct": result["properties"].get("eo:cloud_cover"),
        "bounds": args.bbox,
        "catalog": "Element 84 Earth Search Sentinel-2 L2A",
        "phase": "catalog_only",
        "license": "Copernicus Sentinel Data legal notice",
    }
    write_json(args.output, metadata)
    if args.pixels:
        try:
            metrics = await anyio.to_thread.run_sync(chip, result, args.bbox)
        except (ImportError, ValueError, OSError) as error:
            print(f"Catalog verified. Pixel read blocked ({type(error).__name__}).")
            return
        write_json(args.output, metrics | {"phase": "pixels_verified"})
        metadata = metrics
    print({key: metadata[key] for key in ("scene_id", "acquired_at", "cloud_cover_pct")})


def main():
    parser = argparse.ArgumentParser(description="Bounded EcoNav GeoAI research workflows.")
    commands = parser.add_subparsers(dest="command", required=True)
    aud = commands.add_parser("audit")
    aud.add_argument("--output", type=Path, default=OUT / "audit.json")
    geo = commands.add_parser("context")
    geo.add_argument("--dataset", required=True)
    geo.add_argument("--station", required=True)
    geo.add_argument("--lat", required=True, type=float)
    geo.add_argument("--lon", required=True, type=float)
    geo.add_argument("--radius", type=float, default=100)
    geo.add_argument("--output", type=Path, default=OUT / "station-context.json")
    get = commands.add_parser("collect")
    get.add_argument("--station", type=int, required=True)
    get.add_argument(
        "--sensor", type=int, help="Opt-in OpenAQ v3 hourly sensor; omitted uses public archive."
    )
    get.add_argument("--pages", type=int, default=1, choices=range(1, 6))
    get.add_argument("--start", required=True, type=date.fromisoformat)
    get.add_argument("--end", required=True, type=date.fromisoformat)
    get.add_argument("--with-forecast", action="store_true")
    get.add_argument("--with-reanalysis", action="store_true")
    get.add_argument("--output", type=Path, default=OUT / "sources.json")
    data = commands.add_parser("build")
    data.add_argument("--input", type=Path, required=True, action="append")
    data.add_argument("--features", type=Path, help="Station keyed timestamped extra features JSON")
    data.add_argument(
        "--publications", type=Path, help="Trusted verified forecast publication JSON"
    )
    data.add_argument("--target", choices=TRAINABLE, required=True)
    data.add_argument("--output", type=Path, default=Path("data/processed/phase7/dataset.json"))
    training = commands.add_parser("train")
    training.add_argument("--dataset", type=Path, required=True)
    training.add_argument("--gates", type=Path)
    training.add_argument("--features")
    training.add_argument("--seed", type=int, default=42)
    training.add_argument("--coverage", type=float)
    training.add_argument("--trees", type=int, default=32)
    training.add_argument("--depth", type=int, default=6)
    training.add_argument("--alpha", type=float, default=10)
    training.add_argument("--model", action="append", choices=("ridge", "random_forest"))
    training.add_argument(
        "--report", type=Path, default=Path("data/processed/phase7/training.json")
    )
    approval = commands.add_parser("registry")
    approval.add_argument("model_id")
    approval.add_argument("status", choices=("approved", "retired", "rejected"))
    ras = commands.add_parser("satellite")
    ras.add_argument("--start", required=True, type=date.fromisoformat)
    ras.add_argument("--end", required=True, type=date.fromisoformat)
    ras.add_argument("--bbox", type=float, nargs=4, default=(77.213, 28.6275, 77.2265, 28.6395))
    ras.add_argument("--pixels", action="store_true")
    ras.add_argument("--output", type=Path, default=OUT / "sentinel.json")
    args = parser.parse_args()
    try:
        if args.command == "audit":
            asyncio.run(audit(args.output))
        elif args.command == "context":
            asyncio.run(geographic_context(args))
        elif args.command == "collect":
            asyncio.run(collect(args))
        elif args.command == "satellite":
            asyncio.run(satellite(args))
        elif args.command == "build":
            construct(args)
        elif args.command == "train":
            fit(args)
        else:
            print(transition(get_settings().ML_MODEL_DIRECTORY, args.model_id, args.status))
    except Exception as error:
        raise SystemExit(
            f"Research workflow failed ({type(error).__name__}). Check bounded inputs, source and output."
        ) from None


if __name__ == "__main__":
    main()
