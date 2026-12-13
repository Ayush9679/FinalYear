import argparse
import asyncio
import csv
import json
from pathlib import Path
from random import Random
from statistics import mean, median
from time import perf_counter

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import make_engine
from app.core.exceptions import AppError
from app.repositories.routing import dataset
from app.schemas.routing import Journey
from app.services.routing.service import Routing


async def benchmark(args):
    cfg = get_settings()
    engine = make_engine(cfg, cfg.migration_database_url())
    sessions = async_sessionmaker(engine)
    routing = Routing(cfg, sessions)
    try:
        async with sessions() as db:
            graph = await dataset(db, args.study_area, args.dataset)
            nodes = (
                (
                    await db.execute(
                        text("""
                SELECT ST_Y(n.geom) AS latitude,ST_X(n.geom) AS longitude
                FROM pedestrian_nodes n JOIN geospatial_datasets d ON n.dataset_id=d.id
                WHERE d.id=:id AND ST_Covers(d.boundary,n.geom) ORDER BY n.osm_id LIMIT 30000
            """),
                        {"id": graph["version"]},
                    )
                )
                .mappings()
                .all()
            )
        random = Random(args.seed)
        if args.pairs_file:
            with args.pairs_file.open("r", encoding="utf-8") as file:
                pairs = json.load(file)
            if not 1 <= len(pairs) <= args.pairs:
                raise ValueError("Input file exceeds the configured pair limit.")
        else:
            pairs = [
                {"origin": dict(origin), "destination": dict(destination)}
                for origin, destination in (random.sample(nodes, 2) for _ in range(args.pairs - 1))
            ] + [{"origin": {"latitude": 0, "longitude": 0}, "destination": dict(nodes[0])}]
        rows, samples = [], []
        candidates = asyncio.Semaphore(3)

        async def run_pair(index, pair, snapshot, only_cold=False):
            async with candidates:
                preferences = {
                    "walking_speed_kmh": args.speed,
                    "max_detour_percent": args.detour
                    if args.detour is not None
                    else (0, 25, 50)[index % 3],
                    "heat_priority": (50, 70, 30)[index % 3],
                }
                started = perf_counter()
                payload = Journey(
                    **pair,
                    study_area=args.study_area,
                    dataset_id=graph["version"],
                    snapshot_id=snapshot,
                    mode=args.mode,
                    preferences=preferences,
                    alternatives=3,
                )
                try:
                    result = await routing.run(payload)
                except AppError as error:
                    return [
                        {
                            "pair": index,
                            **pair,
                            "snapshot": snapshot,
                            "dataset": graph["version"],
                            "mode": mode,
                            "status": error.code,
                            "runtime_ms": (perf_counter() - started) * 1000,
                            "preferences": preferences,
                        }
                        for mode in args.report_mode
                    ], None
                elapsed = (perf_counter() - started) * 1000
                output = []
                for mode in args.report_mode:
                    match = result["objective_routes"].get(mode)
                    output.append(
                        {
                            "pair": index,
                            **pair,
                            "snapshot": snapshot,
                            "dataset": graph["version"],
                            "mode": mode,
                            "status": result["objectives"].get(mode, "not_returned"),
                            "algorithm": result["algorithm"],
                            "search_limited": result["search_limited"],
                            "runtime_ms": elapsed,
                            "graph_cache": result["graph_cache"],
                            "graph_access_ms": result["graph_access_ms"],
                            "preferences": preferences,
                        }
                        | (
                            {
                                key: match[key]
                                for key in (
                                    "route_id",
                                    "distance_m",
                                    "estimated_duration_seconds",
                                    "comparison",
                                    "experimental_heat_exposure_score_minutes",
                                    "modeled_pm25_exposure_ug_min_m3",
                                    "environmental_coverage",
                                )
                            }
                            if match
                            else {}
                        )
                    )
                return output, result if only_cold or index < 3 else None

        for snapshot in args.snapshot:
            first, sample = await run_pair(0, pairs[0], snapshot, True)
            rows.extend(first)
            if sample:
                samples.append({"pair": 0, "snapshot": snapshot, "result": sample})
            jobs = await asyncio.gather(
                *(run_pair(i, pair, snapshot) for i, pair in enumerate(pairs[1:], 1))
            )
            for output, sample in jobs:
                rows.extend(output)
                if sample:
                    samples.append(
                        {"pair": output[0]["pair"], "snapshot": snapshot, "result": sample}
                    )
        summary = []
        for snapshot in args.snapshot:
            by_snapshot = [row for row in rows if row["snapshot"] == snapshot]
            for mode in args.report_mode:
                group = [row for row in by_snapshot if row["mode"] == mode]
                valid = [row for row in group if "route_id" in row]
                baseline = {
                    row["pair"]: row.get("route_id")
                    for row in by_snapshot
                    if row["mode"] == "shortest"
                }
                summary.append(
                    {
                        "snapshot": snapshot,
                        "mode": mode,
                        "requests": len(group),
                        "available": len(valid),
                        "status_counts": {
                            label: sum(row["status"] == label for row in group)
                            for label in sorted({row["status"] for row in group})
                        },
                        "same_as_shortest": sum(
                            row["route_id"] == baseline.get(row["pair"]) for row in valid
                        ),
                        **{
                            field: {
                                "mean": mean(values),
                                "median": median(values),
                                "min": min(values),
                                "max": max(values),
                            }
                            for field in (
                                "distance_m",
                                "estimated_duration_seconds",
                                "runtime_ms",
                                "experimental_heat_exposure_score_minutes",
                                "modeled_pm25_exposure_ug_min_m3",
                            )
                            if (
                                values := [
                                    row[field]
                                    for row in (group if field == "runtime_ms" else valid)
                                    if row.get(field) is not None
                                ]
                            )
                        },
                    }
                )
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "benchmark.json").write_text(
            json.dumps(
                {"seed": args.seed, "pairs": pairs, "summary": summary, "results": rows}, indent=2
            ),
            encoding="utf-8",
        )
        (args.output / "sample_routes.json").write_text(
            json.dumps(samples, indent=2), encoding="utf-8"
        )
        with (args.output / "benchmark.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=sorted({key for row in rows for key in row}))
            writer.writeheader()
            writer.writerows(
                {
                    k: json.dumps(v, sort_keys=True) if isinstance(v, dict) else v
                    for k, v in row.items()
                }
                for row in rows
            )
        print(json.dumps(summary))
    finally:
        await routing.close()
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(
        description="Run a read-only benchmark on public research coordinate pairs."
    )
    parser.add_argument("--study-area", default="connaught-place")
    parser.add_argument("--dataset")
    parser.add_argument("--snapshot", action="append", required=True)
    parser.add_argument("--pairs", type=int, choices=range(2, 51), default=30)
    parser.add_argument("--pairs-file", type=Path)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--speed", type=float, default=4)
    parser.add_argument("--detour", type=int)
    parser.add_argument(
        "--mode",
        choices=("shortest", "fastest", "heat", "pollution", "balanced", "personalized"),
        default="heat",
    )
    parser.add_argument("--report-mode", action="append")
    parser.add_argument("--output", type=Path, default=Path("data/raw/routing"))
    args = parser.parse_args()
    args.report_mode = args.report_mode or ["shortest", "fastest", "heat", "pollution", "balanced"]
    if len(args.snapshot) > 3:
        parser.error("At most three snapshots.")
    try:
        asyncio.run(benchmark(args))
    except Exception as exc:
        raise SystemExit(
            f"Benchmark failed ({type(exc).__name__}). Verify study, preferences and guarded target."
        ) from None


if __name__ == "__main__":
    main()
