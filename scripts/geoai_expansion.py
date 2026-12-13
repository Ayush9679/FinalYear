"""Run bounded Phase 7B acquisition and reproducible local experiments."""

import argparse
import asyncio
import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median

import httpx

from app.ai.acquisition import Download, acquire, cached
from app.ai.dataset import WEATHER_FIELDS, Gates, dataset_fingerprint, digest, readiness
from app.ai.expansion import fixed_lead_samples, hourly_observations, read_dataset, write_dataset
from app.ai.registry import load, read_json, save, write_json
from app.core.config import get_settings
from app.providers.noaa import STATIONS, annual_url, inventory, temperatures
from app.providers.previous_runs import batches, unpack
from app.providers.research_data import archive_url, parse_archive
from app.schemas.environment import Point, parse_time

RAW = Path("data/raw/phase7b")
PROCESSED = Path("data/processed/phase7b")
INVENTORY = Path("research/delhi_monitoring_sites.json")
DELHI = (76.65, 28.15, 77.70, 28.99)
THERMAL_REGION = (75.5, 26.9, 79.0, 30.2)
NOAA_INDEX = Download(STATIONS, RAW / "noaa" / "ghcnh-stations.txt", 5_000_000)


def dates(start, end):
    if not 0 <= (end - start).days < 366 or end >= datetime.now(UTC).date():
        raise ValueError("Choose up to 366 completed dates.")
    return (start + timedelta(days=i) for i in range((end - start).days + 1))


def sites(ids):
    inventory = read_json(INVENTORY)
    keys = sorted(set(ids or inventory["locations"]), key=int)
    if not keys or len(keys) > 30 or any(key not in inventory["locations"] for key in keys):
        raise ValueError("Use a verified site ID from the research inventory.")
    locations = {}
    for key in keys:
        name, provider, *license = inventory["locations"][key]
        locations[key] = {
            "name": name,
            "provider": provider,
            "license": license[0] if license else None,
            "metadata_url": inventory["source"] + key,
        }
    return locations


def archive_plan(start, end, selected):
    return [
        Download(archive_url(int(station), day), RAW / "openaq" / station / f"{day}.csv.gz", 131072)
        for day in dates(start, end)
        for station in selected
    ]


def noaa_plan(start, end, selected):
    return [
        Download(annual_url(station, year), RAW / "noaa" / f"{station}-{year}.psv", 16_000_000)
        for station in selected
        for year in range(start.year, end.year + 1)
    ]


def pollution(args):
    selected = sites(args.stations)
    inventory_rows = {}
    observations = defaultdict(list)
    for item in archive_plan(args.start, args.end, selected):
        station = item.path.parent.name
        site = inventory_rows.setdefault(
            station, selected[station] | {"quality": Counter(), "coordinates": Counter()}
        )
        receipt = cached(item)
        if not receipt or receipt["status"] == "missing":
            site["quality"]["missing_file" if receipt else "uncollected_file"] += 1
            continue
        site["quality"]["available_files"] += 1
        rows, source_stats = parse_archive(
            item.path.read_bytes(),
            int(station),
            item.url,
            provider=site["provider"],
            license=site["license"],
            targets=args.targets,
        )
        for key in ("raw_rows", "target_rows", "rejected"):
            site["quality"][key] += source_stats[key]
        accepted = hourly_observations(rows, args.bbox, site["quality"])
        for row in accepted:
            site["coordinates"][row.point.latitude, row.point.longitude] += 1
            site["quality"]["accepted_" + row.target] += 1
            observations[row.target].append(row)
    for site in inventory_rows.values():
        coords = site.pop("coordinates")
        site["observed_coordinates"] = [
            {"latitude": lat, "longitude": lon, "observations": count}
            for (lat, lon), count in sorted(coords.items())
        ]
    return observations, inventory_rows


def thermal(args):
    if not cached(NOAA_INDEX):
        raise ValueError("Run noaa-index to cache the authoritative station inventory.")
    available = inventory(NOAA_INDEX.path.read_bytes(), args.bbox)
    selected = sorted(set(args.stations or available))
    if not selected or len(selected) > 30 or set(selected) - available.keys():
        raise ValueError("Choose up to 30 inventory stations within the study region.")
    report = {key: available[key] | {"quality": Counter()} for key in selected}
    by_site = defaultdict(list)
    for item in noaa_plan(args.start, args.end, selected):
        station, year = item.path.stem.rsplit("-", 1)
        receipt = cached(item)
        if not receipt or receipt["status"] == "missing":
            report[station]["quality"]["missing_file" if receipt else "uncollected_file"] += 1
            continue
        rows, stats = temperatures(
            item.path.read_bytes(), station, available[station], int(year), args.start, args.end
        )
        report[station]["quality"].update(stats)
        report[station]["quality"]["available_files"] += 1
        by_site[station].extend(rows)
    observations = []
    for station, rows in by_site.items():
        accepted = hourly_observations(rows, args.bbox, report[station]["quality"])
        report[station]["quality"]["accepted_station_hours"] = len(accepted)
        observations.extend(accepted)
    return {"air_temperature": observations}, report


async def prepare(args):
    list(dates(args.start, args.end))
    observations, site_report = (
        thermal(args) if args.targets == ["air_temperature"] else pollution(args)
    )
    grouped = defaultdict(Counter)
    for rows in observations.values():
        for row in rows:
            grouped[row.station][row.point.latitude, row.point.longitude] += 1
    if not grouped:
        raise ValueError("No eligible observations in the cached inputs.")
    points = {
        station: Point(
            latitude=counts.most_common(1)[0][0][0], longitude=counts.most_common(1)[0][0][1]
        )
        for station, counts in grouped.items()
    }
    plans = [
        (keys, Download(url, RAW / "forecasts" / f"{digest(url)}.json", 1_000_000))
        for keys, url in batches(points, args.start - timedelta(days=1), args.end)
    ]
    await download(args, [item for _, item in plans], "forecasts-" + args.name)
    if args.dry_run:
        return
    forecast = defaultdict(dict)
    files_loaded = 0
    for keys, item in plans:
        receipt = cached(item)
        if not receipt or receipt["status"] != "ok":
            continue
        files_loaded += 1
        series = unpack(
            read_json(item.path, item.limit),
            [points[key] for key in keys],
            parse_time(receipt["retrieved_at"]),
        )
        for key, data in zip(keys, series, strict=True):
            meta = data.source.model_dump(mode="json") | {
                "grid_point": data.source_point.model_dump(),
                "request_sha256": receipt["sha256"],
                "predictor_units": {key: data.parameters[key].unit for key in WEATHER_FIELDS},
            }
            for i, stamp in enumerate(data.valid_times):
                features = {field: data.parameters[field].values[i] for field in WEATHER_FIELDS}
                forecast[key][stamp] = features, meta
    root = PROCESSED / args.name
    write_json(root / "stations.json", site_report)
    for target in args.targets:
        filtered = []
        qc = Counter()
        source_rows = observations.get(target, [])
        for row in source_rows:
            point = points[row.station]
            if (
                abs(point.latitude - row.point.latitude) > 0.0005
                or abs(point.longitude - row.point.longitude) > 0.0005
            ):
                qc["station_coordinate_shift"] += 1
                continue
            filtered.append(row)
        samples = list(fixed_lead_samples(filtered, forecast, qc))
        coverage = Counter(row.observation.station for row in samples)
        manifest = write_dataset(root / target, samples) | {
            "target": target,
            "independent_rows_before_alignment": len(source_rows),
            "eligible_rows_by_station": dict(sorted(coverage.items())),
            "median_eligible_rows_per_station": median(coverage.values()) if coverage else 0,
            "alignment_exclusions": dict(qc),
            "data_window": [args.start.isoformat(), args.end.isoformat()],
            "bbox": args.bbox,
            "forecast_plan_complete": files_loaded == len(plans),
        }
        write_json(root / target / "dataset.json", manifest)
        print(manifest, flush=True)


def fit(args):
    from app.ai.training import train

    folder = PROCESSED / args.name / args.target
    rows = read_dataset(folder / "samples.jsonl.gz")
    manifest = read_json(folder / "dataset.json")
    if dataset_fingerprint(rows) != manifest["fingerprint"]:
        raise ValueError("Dataset fingerprint differs from its manifest.")
    if not manifest["forecast_plan_complete"]:
        raise ValueError("Resume forecast acquisition before fitting this dataset.")
    report = readiness(rows, Gates())
    if report["synthetic"] or report["blockers"]:
        write_json(folder / "experiment.json", {"status": "blocked", "readiness": report})
        print(report)
        return
    cfg = get_settings()
    candidates = ("ridge", "random_forest")
    options = {"coverage": cfg.ML_DEFAULT_INTERVAL_COVERAGE, "seed": args.seed}
    try:
        selected, predictions = train(rows, Gates(), candidates=candidates, **options)
    except ValueError as error:
        write_json(
            folder / "experiment.json",
            {"status": "blocked", "reason": str(error), "readiness": report},
        )
        print(str(error))
        return
    registry = cfg.ML_MODEL_DIRECTORY
    models = {}
    alternative = tuple(name for name in candidates if name != selected["chosen_model"])
    alternative_card, alternative_predictions = train(
        rows, Gates(), candidates=alternative, **options
    )
    alternative_card["eligible_for_approval"] = False
    alternative_card["approval_blockers"].append("not_selected_on_validation")
    for card, estimates in ((selected, predictions), (alternative_card, alternative_predictions)):
        identifier = save(registry, card, estimates)
        persisted, _ = load(registry, identifier)
        models[card["chosen_model"]] = {
            "id": identifier,
            "sha256": persisted["artifact_sha256"],
            "status": persisted["status"],
            "approval_blockers": persisted["approval_blockers"],
        }
    write_json(
        folder / "experiment.json",
        {
            "target": args.target,
            "selected": selected["chosen_model"],
            "baseline": selected["chosen_baseline"],
            "fingerprint": manifest["fingerprint"],
            "models": models,
            "splits": selected["split_counts"],
        },
    )
    print(models)


async def download(args, plan, label):
    if len(plan) > args.files:
        raise ValueError(
            "Plan exceeds the file count. Increase the explicit budget or stage dates."
        )
    estimate = {
        "planned_files": len(plan),
        "maximum_requests": args.requests,
        "byte_budget": args.mib * 1024**2,
        "per_file_size_ceiling_total": sum(item.limit for item in plan),
        "deadline_seconds": args.seconds,
        "workers": args.workers,
    }
    print(estimate, flush=True)
    if args.dry_run:
        return
    async with httpx.AsyncClient(timeout=15) as client:
        report = await acquire(
            client,
            plan,
            requests=args.requests,
            byte_budget=estimate["byte_budget"],
            seconds=args.seconds,
            workers=args.workers,
            retry_missing=args.retry_missing,
        )
    write_json(RAW / "manifests" / f"{label}.json", estimate | report)
    print({k: v for k, v in report.items() if k != "errors"} | {"errors": len(report["errors"])})


def budgets(parser):
    parser.add_argument("--files", type=int, default=200)
    parser.add_argument("--requests", type=int, default=250)
    parser.add_argument("--mib", type=int, default=32)
    parser.add_argument("--seconds", type=int, default=240)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=6)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--retry-missing", action="store_true")


def window(parser):
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--stations", nargs="+")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    archive = commands.add_parser("archive")
    window(archive)
    budgets(archive)
    noaa_index = commands.add_parser("noaa-index")
    budgets(noaa_index)
    noaa = commands.add_parser("noaa")
    window(noaa)
    budgets(noaa)
    noaa.add_argument("--bbox", type=float, nargs=4, default=THERMAL_REGION)
    preparation = commands.add_parser("prepare")
    window(preparation)
    budgets(preparation)
    preparation.add_argument(
        "--targets", nargs="+", choices=("pm25", "pm10", "air_temperature"), required=True
    )
    preparation.add_argument("--bbox", nargs=4, type=float)
    preparation.add_argument("--name", required=True)
    training = commands.add_parser("fit")
    training.add_argument("--name", required=True)
    training.add_argument("--target", choices=("pm25", "pm10", "air_temperature"), required=True)
    training.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if hasattr(args, "name") and not re.fullmatch(r"[a-z0-9-]{1,30}", args.name):
        parser.error("Use a lowercase study name with at most 30 characters.")
    if args.command == "fit":
        fit(args)
        return
    if not (1 <= args.files <= 11000 and 1 <= args.requests <= 12000 and 1 <= args.mib <= 300):
        parser.error("Acquisition budgets exceed the supported limits.")
    if not 1 <= args.seconds <= 1800:
        parser.error("The acquisition deadline must fall within 1–1800 seconds.")
    if args.command == "noaa-index":
        asyncio.run(download(args, [NOAA_INDEX], "noaa-index"))
        return
    if args.command == "prepare":
        if "air_temperature" in args.targets and len(args.targets) != 1:
            parser.error("Prepare NOAA and OpenAQ study inputs separately.")
        args.bbox = args.bbox or (THERMAL_REGION if args.targets == ["air_temperature"] else DELHI)
        asyncio.run(prepare(args))
        return
    if args.command == "noaa":
        if not cached(NOAA_INDEX):
            parser.error("Run noaa-index to cache the authoritative station inventory.")
        available = inventory(NOAA_INDEX.path.read_bytes(), args.bbox)
        selected = sorted(set(args.stations or available))
        if not selected or len(selected) > 30 or set(selected) - available.keys():
            parser.error("Choose up to 30 GHCNh inventory stations inside the bounding box.")
        list(dates(args.start, args.end))
        asyncio.run(
            download(
                args, noaa_plan(args.start, args.end, selected), f"noaa-{args.start}-{args.end}"
            )
        )
        return
    selected = sites(args.stations)
    asyncio.run(
        download(
            args, archive_plan(args.start, args.end, selected), f"openaq-{args.start}-{args.end}"
        )
    )


if __name__ == "__main__":
    main()
