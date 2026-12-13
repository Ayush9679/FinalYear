import argparse
import asyncio
import csv
import json
from pathlib import Path

from shapely import from_wkb, orient_polygons
from shapely.geometry import mapping
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import make_engine
from app.models.risk import RiskSnapshot
from app.repositories.risk import export_records
from app.services.risk.presentation import exposure_properties


def geometry(row: dict) -> dict:
    return mapping(
        orient_polygons(row["geometry"] if "geometry" in row else from_wkb(bytes(row["wkb"])))
    )


def write_exports(output: Path, manifest: dict, roads: list[dict], grid: list[dict]) -> Path:
    destination = output / manifest["id"]
    destination.mkdir(parents=True, exist_ok=True)
    if len(roads) > 30000 or len(grid) > 5000:
        raise ValueError("Snapshot exceeds the export budget.")

    def write_geojson(name, rows, key):
        features = []
        for row in rows:
            props = exposure_properties(manifest, row) | {key: str(row[key])}
            if key == "edge_id":
                props["length_m"] = row["length_m"]
            else:
                props["area_m2"] = row["area_m2"]
            features.append(
                {
                    "type": "Feature",
                    "id": str(row[key]),
                    "geometry": geometry(row),
                    "properties": props,
                }
            )
        (destination / name).write_text(
            json.dumps(
                {"type": "FeatureCollection", "features": features},
                ensure_ascii=False,
                allow_nan=False,
            ),
            encoding="utf-8",
        )

    write_geojson("road_exposure.geojson", roads, "edge_id")
    write_geojson("grid.geojson", grid, "cell_id")
    with (destination / "road_exposure.csv").open("w", encoding="utf-8", newline="") as file:
        records = []
        for row in roads:
            values = exposure_properties(manifest, row) | {
                "edge_id": str(row["edge_id"]),
                "length_m": row["length_m"],
            }
            records.append(
                {
                    key: json.dumps(value, sort_keys=True)
                    if isinstance(value, (list, dict))
                    else value
                    for key, value in values.items()
                }
            )
        if records:
            writer = csv.DictWriter(file, fieldnames=list(records[0]))
            writer.writeheader()
            writer.writerows(records)
    for name, data in (("sensitivity.json", manifest["sensitivity"]), ("manifest.json", manifest)):
        (destination / name).write_text(
            json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
        )
    return destination


async def export_existing(identifier: str, output: Path):
    settings = get_settings()
    engine = make_engine(settings, settings.migration_database_url())
    try:
        async with async_sessionmaker(engine)() as db:
            manifest = await db.scalar(
                select(RiskSnapshot.manifest).where(RiskSnapshot.id == identifier)
            )
            if manifest is None:
                raise ValueError("Snapshot is unavailable.")
            roads, grid = await export_records(db, identifier)
        return write_exports(output, manifest, roads, grid)
    finally:
        await engine.dispose()


def main():
    import re

    parser = argparse.ArgumentParser(description="Export an existing bounded risk snapshot.")
    parser.add_argument("snapshot_id")
    parser.add_argument("--output", type=Path, default=Path("data/raw/risk"))
    args = parser.parse_args()
    if not re.fullmatch("[a-f0-9]{64}", args.snapshot_id):
        raise SystemExit("Invalid snapshot fingerprint.")
    try:
        path = asyncio.run(export_existing(args.snapshot_id, args.output))
    except (ValueError, RuntimeError, OSError, SQLAlchemyError):
        raise SystemExit(
            "Snapshot export failed. Check the guarded target and snapshot ID."
        ) from None
    print(path)


if __name__ == "__main__":
    main()
