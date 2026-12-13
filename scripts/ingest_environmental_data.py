import argparse
import asyncio
import csv
import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import httpx
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import make_engine
from app.providers.environment_http import EnvironmentalHTTP, ProviderError
from app.providers.open_meteo import HISTORY_PRODUCTS, OpenMeteo, fields_for
from app.providers.openaq import OpenAQ
from app.repositories.environment import SCHEMA_VERSION, Dataset, dataset_identity, store_dataset
from app.schemas.environment import Point, Series, parse_time

PRODUCTS = (*HISTORY_PRODUCTS, "station_measurements", "station_hourly")
DEFAULT_POINT = Point(latitude=28.6328, longitude=77.2197)


def cli():
    parser = argparse.ArgumentParser(
        description="Collect a bounded environmental research dataset."
    )
    parser.add_argument("--product", action="append", choices=PRODUCTS, required=True)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--run", type=parse_time, help="UTC initialization of one ECMWF IFS run")
    parser.add_argument(
        "--point", nargs=2, type=float, metavar=("LATITUDE", "LONGITUDE"), action="append"
    )
    parser.add_argument(
        "--coordinate-file", type=Path, help="CSV with latitude and longitude columns"
    )
    parser.add_argument("--variables", help="Comma-separated Open-Meteo field names")
    parser.add_argument("--station-id", type=int)
    parser.add_argument("--sensor-id", type=int)
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument(
        "--request-limit",
        type=int,
        default=12,
        help="Max logical upstream requests, before retries",
    )
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--retries", type=int, default=1)
    parser.add_argument("--format", choices=("csv", "json"), default="csv")
    parser.add_argument("--output", type=Path, default=Path("data/raw/environment"))
    parser.add_argument(
        "--persist", action="store_true", help="Write snapshots to guarded Neon development"
    )
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def plan(args):
    if not (
        1 <= args.pages <= 10
        and 1 <= args.request_limit <= 50
        and 1 <= args.concurrency <= 5
        and 0 <= args.retries <= 3
    ):
        raise ValueError("Use 1-10 pages, 1-50 requests, 1-5 concurrent requests and 0-3 retries.")
    points = [Point(latitude=lat, longitude=lon) for lat, lon in (args.point or [])]
    if args.coordinate_file:
        with args.coordinate_file.open(newline="", encoding="utf-8-sig") as file:
            for row in csv.DictReader(file):
                points.append(Point(latitude=row["latitude"], longitude=row["longitude"]))
                if len(points) > 25:
                    raise ValueError("Maximum 25 study coordinates per run.")
    points = points or [DEFAULT_POINT]
    if len(points) > 25:
        raise ValueError("Maximum 25 study coordinates per run.")
    products = tuple(dict.fromkeys(args.product))
    meteo = [product for product in products if product in HISTORY_PRODUCTS]
    stations = [product for product in products if product not in HISTORY_PRODUCTS]
    variables = (
        tuple(sorted({item.strip() for item in args.variables.split(",")}))
        if args.variables
        else None
    )
    if variables and any(not set(variables) <= fields_for(product).keys() for product in meteo):
        raise ValueError(
            "The variable list must be supported by every selected Open-Meteo product."
        )
    if "single_run" in meteo and (
        not args.run
        or args.run.utcoffset() != timedelta(0)
        or args.run >= datetime.now(UTC)
        or args.run.minute
        or args.run.second
        or args.run.microsecond
    ):
        raise ValueError("An archived run requires a past UTC initialization hour.")
    if stations or any(product != "single_run" for product in meteo):
        today = datetime.now(UTC).date()
        if (
            not args.start
            or not args.end
            or not 0 <= (args.end - args.start).days < 14
            or args.end >= today
        ):
            raise ValueError("Use a past inclusive date range of 1 to 14 days.")
    if stations and (
        not args.station_id or args.station_id < 1 or not args.sensor_id or args.sensor_id < 1
    ):
        raise ValueError("Station data requires positive station and sensor IDs.")
    jobs = [(product, points[i : i + 5]) for product in meteo for i in range(0, len(points), 5)]
    count = len(jobs) + ((1 + len(stations) * args.pages) if stations else 0)
    if count > args.request_limit:
        raise ValueError("The plan exceeds the request limit.")
    return jobs, stations, variables, count


async def collect(args, jobs, stations, variables):
    settings = get_settings().model_copy(
        update={
            "ENVIRONMENT_MAX_CONCURRENT_REQUESTS": args.concurrency,
            "ENVIRONMENT_MAX_RETRIES": args.retries,
        }
    )
    target = settings.migration_database_url() if args.persist else None
    async with httpx.AsyncClient() as client:
        transport = EnvironmentalHTTP(client, settings)
        meteo, aq = OpenMeteo(transport), OpenAQ(transport)

        async def fetch(product, points):
            return await meteo.series(
                product,
                points,
                start=args.start,
                end=args.end,
                variables=variables,
                run=args.run if product == "single_run" else None,
            )

        # TaskGroup cancels sibling reads on failure, then closes the shared client.
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(fetch(product, points)) for product, points in jobs]
        datasets: list[Dataset] = [row for task in tasks for row in task.result()]
        if stations:
            site = await aq.station(args.station_id)
            for product in stations:
                for number in range(1, args.pages + 1):
                    batch = await aq.history(
                        site,
                        args.sensor_id,
                        datetime.combine(args.start, time.min, UTC),
                        datetime.combine(args.end + timedelta(days=1), time.min, UTC),
                        number,
                        100,
                        hourly=product == "station_hourly",
                    )
                    datasets.append(batch)
                    if len(batch.results) < batch.limit or (
                        batch.found is not None and number * batch.limit >= batch.found
                    ):
                        break
    written = 0
    if target is not None:
        engine = make_engine(settings, target)
        try:
            sessions = async_sessionmaker(engine)
            async with sessions.begin() as db:
                for dataset in datasets:
                    written += await store_dataset(db, dataset)
        finally:
            await engine.dispose()
    return datasets, written


def rows(dataset: Dataset) -> Iterator[dict]:
    if isinstance(dataset, Series):
        for index, stamp in enumerate(dataset.valid_times):
            for name, column in dataset.parameters.items():
                yield {
                    "valid_at": stamp.isoformat(),
                    "parameter": name,
                    "value": column.values[index],
                    "unit": column.unit,
                    "upstream_unit": column.upstream_unit,
                    "aqi_standard": column.aqi_standard,
                    "lead_seconds": dataset.lead_seconds[index] if dataset.lead_seconds else None,
                    "quality_flags": "|".join(column.quality_flags),
                }
    else:
        for reading in dataset.results:
            yield reading.model_dump(mode="json")


def export(args, datasets):
    args.output.mkdir(parents=True, exist_ok=True)
    metadata = []
    for dataset in datasets:
        fingerprint, payload = dataset_identity(dataset)
        row_set = list(rows(dataset))
        name = args.output / f"{fingerprint}.{args.format}"
        temporary = name.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8", newline="") as output:
            if args.format == "json":
                json.dump(payload, output, ensure_ascii=False, indent=2)
            elif row_set:
                writer = csv.DictWriter(output, fieldnames=row_set[0].keys())
                writer.writeheader()
                writer.writerows(row_set)
        temporary.replace(name)
        metadata.append(
            {
                "file": name.name,
                "fingerprint": fingerprint,
                "source": dataset.source.model_dump(mode="json"),
                "requested": dataset.requested.model_dump()
                if isinstance(dataset, Series)
                else None,
                "source_point": (
                    dataset.source_point.model_dump()
                    if isinstance(dataset, Series) and dataset.source_point
                    else None
                ),
                "station": dataset.station.model_dump(mode="json")
                if not isinstance(dataset, Series) and dataset.station
                else None,
                "output_interval_seconds": dataset.temporal_resolution_seconds
                if isinstance(dataset, Series)
                else None,
                "start_valid_time": min((row["valid_at"] for row in row_set), default=None),
                "end_valid_time": max((row["valid_at"] for row in row_set), default=None),
                "units": sorted({row["unit"] for row in row_set if row["unit"] is not None}),
                "missing_values": sum(row["value"] is None for row in row_set),
                "row_count": len(row_set),
            }
        )
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "acquired_at": datetime.now(UTC).isoformat(),
        "query": {
            "products": args.product,
            "start": str(args.start) if args.start else None,
            "end": str(args.end) if args.end else None,
            "variables": args.variables,
            "run": args.run.isoformat() if args.run else None,
            "station_id": args.station_id,
            "sensor_id": args.sensor_id,
            "pages": args.pages,
        },
        "datasets": metadata,
    }
    temporary = args.output / "manifest.tmp"
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(args.output / "manifest.json")


def main() -> None:
    args = cli()
    try:
        jobs, stations, variables, count = plan(args)
    except (ValueError, KeyError, OSError):
        raise SystemExit(
            "Invalid ingestion input. Check coordinates, dates, variables and request limits."
        ) from None
    if args.dry_run:
        print(f"Planned upstream requests: {count}. Retry ceiling: {args.retries} per request.")
        return
    try:
        datasets, written = asyncio.run(collect(args, jobs, stations, variables))
        export(args, datasets)
    except ProviderError as exc:
        raise SystemExit(f"Provider request failed ({exc.code}).") from None
    except ExceptionGroup as exc:
        codes = sorted({item.code for item in exc.exceptions if isinstance(item, ProviderError)})
        raise SystemExit(
            f"Provider batch failed ({', '.join(codes) or 'unexpected response'})."
        ) from None
    except (ValueError, RuntimeError, OSError, SQLAlchemyError):
        raise SystemExit(
            "Ingestion failed. Check configuration, target, and output directory."
        ) from None
    print(f"Exported {len(datasets)} datasets. New development database snapshots: {written}.")


if __name__ == "__main__":
    main()
