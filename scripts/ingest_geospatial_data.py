import argparse
import asyncio
import csv
import json
from pathlib import Path
from time import monotonic

from shapely.geometry import mapping, shape
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import make_engine
from app.providers.osm import acquire, local_source
from app.repositories.geospatial import edge_id, feature_id, persist
from app.services.geospatial import acquisition_boundary, bounds_polygon, build, study_boundary

DELHI = (77.2130, 28.6275, 77.2265, 28.6395)


def parse_args():
    parser = argparse.ArgumentParser(description="Build a bounded, versioned pedestrian dataset.")
    parser.add_argument("--slug", required=True)
    parser.add_argument("--name", required=True)
    boundary = parser.add_mutually_exclusive_group()
    boundary.add_argument("--bbox", nargs=4, type=float, metavar=("WEST", "SOUTH", "EAST", "NORTH"))
    boundary.add_argument("--polygon", type=Path)
    parser.add_argument("--source", choices=("overpass", "local"), default="overpass")
    parser.add_argument("--osm-xml", type=Path)
    parser.add_argument("--buffer-m", type=int, default=100)
    parser.add_argument("--radius", type=int, action="append")
    parser.add_argument("--max-area-km2", type=float)
    parser.add_argument("--timeout", type=int)
    parser.add_argument("--request-budget", type=int, choices=(1, 2), default=1)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("data/raw/geospatial"))
    parser.add_argument("--persist", action="store_true")
    parser.add_argument("--activate", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def export(snapshot, folder: Path):
    base = folder / snapshot.manifest["version"]
    base.mkdir(parents=True, exist_ok=True)

    def save(name, data):
        file = base / name
        pending = file.with_suffix(".tmp")
        pending.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        pending.replace(file)

    for group, identifier in (
        ("nodes", lambda version, row: row["osm_id"]),
        ("edges", edge_id),
        ("features", feature_id),
    ):
        features = []
        for row in getattr(snapshot, group):
            features.append(
                {
                    "type": "Feature",
                    "id": str(identifier(snapshot.manifest["version"], row)),
                    "geometry": mapping(row["geometry"]),
                    "properties": {
                        key: value
                        for key, value in row.items()
                        if key not in {"geometry", "context"}
                    },
                }
            )
        save(
            f"{group}.geojson",
            {
                "type": "FeatureCollection",
                "features": features,
                "attribution": snapshot.manifest["attribution"],
            },
        )
    with (base / "edge_context.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("edge_id", "radius_m", "context_json"))
        for row in snapshot.edges:
            for radius, context in row["context"].items():
                writer.writerow(
                    (
                        edge_id(snapshot.manifest["version"], row),
                        radius,
                        json.dumps(context, sort_keys=True),
                    )
                )
    save("manifest.json", snapshot.manifest)


async def run(args):
    import re

    settings = get_settings()
    if not settings.GEOSPATIAL_ENABLED:
        raise ValueError("Geospatial ingestion is disabled.")
    if (
        not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", args.slug)
        or not 1 <= len(args.name.strip()) <= 120
    ):
        raise ValueError("Use a lowercase slug and a non-empty study area name.")
    if args.activate and not args.persist:
        raise ValueError("Activation requires persistence.")
    if (args.source == "local") != bool(args.osm_xml):
        raise ValueError("Use --osm-xml with the local provider.")
    if args.source == "local" and args.bbox is None and args.polygon is None:
        raise ValueError("A local extract requires an explicit study boundary.")
    target = settings.migration_database_url() if args.persist else None
    maximum = (
        args.max_area_km2
        if args.max_area_km2 is not None
        else settings.GEOSPATIAL_MAX_STUDY_AREA_KM2
    )
    if not 0 < maximum <= settings.GEOSPATIAL_MAX_STUDY_AREA_KM2 or not 0 <= args.buffer_m <= 250:
        raise ValueError("Area or boundary buffer exceeds its limit.")
    timeout = args.timeout if args.timeout is not None else settings.OSM_REQUEST_TIMEOUT_SECONDS
    if not 5 <= timeout <= settings.OSM_REQUEST_TIMEOUT_SECONDS:
        raise ValueError("Invalid timeout.")
    radii = tuple(sorted(set(args.radius or (25, 50, 100))))
    if len(radii) > 4 or not all(1 <= x <= 200 for x in radii):
        raise ValueError("Choose up to four feature radii from 1 to 200 metres.")
    if args.polygon:
        with args.polygon.open("rb") as file:
            content = file.read(30_001)
        if len(content) > 30_000:
            raise ValueError("Study polygon file is too large.")
        obj = json.loads(content)
        boundary = shape(obj["geometry"] if obj.get("type") == "Feature" else obj)
    else:
        boundary = bounds_polygon(tuple(args.bbox or DELHI))
    boundary, area = study_boundary(boundary, maximum)
    coverage = acquisition_boundary(boundary, args.buffer_m)
    study_boundary(coverage, settings.GEOSPATIAL_MAX_STUDY_AREA_KM2 * 2)
    if args.dry_run:
        print(
            f"{area:.3f} km2 study area; at most {args.request_budget if args.source == 'overpass' else 0} upstream requests."
        )
        return
    started = monotonic()
    if args.source == "local":
        source = local_source(args.osm_xml)
    else:
        source = await acquire(
            coverage.bounds,
            settings.GEOSPATIAL_CACHE_DIRECTORY,
            endpoint=settings.OSM_OVERPASS_INSTANCE,
            timeout_seconds=timeout,
            user_agent=settings.OSM_USER_AGENT,
            request_budget=args.request_budget,
            refresh=args.refresh,
        )
    download_seconds = round(monotonic() - started, 3)
    snapshot = build(source, args.slug, args.name, boundary, area, coverage, radii, args.buffer_m)
    export(snapshot, args.output)
    if target is not None:
        engine = make_engine(settings, target)
        try:
            async with asyncio.timeout(120), async_sessionmaker(engine).begin() as db:
                inserted = await persist(db, snapshot, activate=args.activate)
        finally:
            await engine.dispose()
    else:
        inserted = False
    print(
        json.dumps(
            {
                "version": snapshot.manifest["version"],
                "source": snapshot.manifest["source"],
                "cached": source.cache_hit,
                "inserted": inserted,
                "activated": args.activate,
                "area_km2": area,
                "acquisition_seconds": download_seconds,
                "build_seconds": snapshot.manifest["build_seconds"],
                "total_seconds": round(monotonic() - started, 3),
                "stats": snapshot.manifest["stats"],
            }
        )
    )


def main():
    try:
        asyncio.run(run(parse_args()))
    except (ValueError, RuntimeError, OSError, SQLAlchemyError, KeyError, TypeError) as exc:
        if isinstance(exc, ValueError) and exc.args and str(exc).startswith("Overpass"):
            raise SystemExit(str(exc)) from None
        raise SystemExit(
            f"Geospatial ingestion failed ({type(exc).__name__}). Check limits, source and target."
        ) from None


if __name__ == "__main__":
    main()
