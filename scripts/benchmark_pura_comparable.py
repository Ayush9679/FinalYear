"""Comparable static-at-departure versus temporal PURA research benchmark.

This is deliberately read-only.  It separates route selection from common
temporal exposure evaluation, so old Phase 6 snapshot totals are not mixed
with forecast-time integrals.
"""

import argparse
import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import mean, median
from time import monotonic, perf_counter

import anyio
import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import make_engine
from app.core.exceptions import AppError
from app.repositories import routing
from app.schemas.environment import Point
from app.services.environment import Environment
from app.services.risk.scoring import Weights
from app.services.routing.engine import geometry, objective, overlay, route_key, search, snap
from app.services.routing.graph import build_graph
from app.services.routing.pura import edge_intensities, from_series, summarize
from app.services.routing.pura import search as pura_search
from app.services.routing.service import DEFAULTS

MODES = ("heat", "pollution", "balanced")


def temporal_cost(part, at, speed, timeline, weights, selected):
    """Static-selection cost: all edge intensities are frozen at departure."""
    heat, pm25, _, _ = edge_intensities(part.edge, at, timeline, weights)
    if (selected["heat"] and heat is None) or (selected["pollution"] and pm25 is None):
        return None
    minutes = part.length / speed / 60
    return minutes * (
        selected["time"]
        + selected["heat"] * (heat or 0) / 100
        + selected["pollution"] * (pm25 or 0) / 100
    )


def exposure(parts, departure, speed, timeline, weights, fallback):
    values = summarize(parts, departure, speed, timeline, weights)
    values.update(
        route_key=route_key(parts),
        distance_m=sum(part.length for part in parts),
        duration_seconds=sum(part.length for part in parts) / speed,
        geometry=geometry(parts, fallback),
        edge_ids=[str(part.edge.id) for part in parts],
    )
    return values


def comparison(static, temporal):
    result = {"identical_route": static["route_key"] == temporal["route_key"]}
    for field in (
        "experimental_heat_exposure_score_minutes",
        "modeled_pm25_exposure_ug_min_m3",
        "modeled_pm10_exposure_ug_min_m3",
    ):
        baseline, candidate = static[field], temporal[field]
        result[field + "_difference"] = (
            None if baseline is None or candidate is None else candidate - baseline
        )
        result[field + "_reduction_percent"] = (
            None
            if baseline is None or candidate is None or baseline == 0
            else (baseline - candidate) / baseline * 100
        )
    result["distance_difference_m"] = temporal["distance_m"] - static["distance_m"]
    return result


async def benchmark(args):
    cfg = get_settings()
    engine = make_engine(cfg, cfg.runtime_database_url())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    speed = DEFAULTS["walking_speed_kmh"] / 3.6
    preferences = DEFAULTS | {"max_detour_percent": args.detour}
    weights = Weights(
        thermal=cfg.RISK_THERMAL_WEIGHT,
        solar=cfg.RISK_SOLAR_WEIGHT,
        geography=cfg.RISK_GEOGRAPHY_WEIGHT,
    )
    try:
        pairs = json.loads(args.pairs.read_text(encoding="utf-8"))["pairs"][: args.limit]
        async with sessions() as db:
            manifest = await routing.dataset(db, args.study_area, None)
            version = manifest["version"]
            rows = await routing.load_rows(db, version)
        graph = await anyio.to_thread.run_sync(
            build_graph, rows, manifest["settings"]["metric_crs"]
        )
        anchor = Point(**pairs[0]["origin"])
        async with httpx.AsyncClient(timeout=cfg.HTTP_TIMEOUT) as client:
            environment = Environment(client, cfg)
            weather, pollution = await asyncio.gather(
                environment.series("weather", anchor, current=False, hours=72),
                environment.series("air_quality", anchor, current=False, hours=72),
            )
            timeline = from_series(weather.data, pollution.data)
            # Reproducible, non-cherry-picked periods: first, middle, and last
            # fully usable forecast hours, evaluated for every pair.
            usable = [stamp for stamp in timeline.times if stamp >= datetime.now(UTC)]
            departure_times = [usable[0], usable[len(usable) // 2], usable[-2]]
            output = []
            radius = min(
                cfg.GEOSPATIAL_MAX_SNAP_DISTANCE_METERS, cfg.ROUTING_MAX_SNAP_DISTANCE_METERS
            )
            for pair_index, pair in enumerate(pairs):
                origin, destination = Point(**pair["origin"]), Point(**pair["destination"])
                try:
                    async with sessions() as db:
                        await routing.cover(db, version, origin, "origin")
                        await routing.cover(db, version, destination, "destination")
                        starts = await routing.nearest_candidates(db, version, origin, radius)
                        ends = await routing.nearest_candidates(db, version, destination, radius)
                    starts, ends = (
                        snap(graph, origin, starts, radius),
                        snap(graph, destination, ends, radius),
                    )
                    if not starts or not ends:
                        raise AppError(404, "NO_ELIGIBLE_SNAP", "No eligible endpoint")
                    start, end = starts[0], ends[0]
                    extra = overlay(graph, start, end)
                    shortest, limited = search(
                        graph,
                        extra,
                        lambda arc: arc.length,
                        float("inf"),
                        monotonic() + cfg.ROUTING_SEARCH_TIMEOUT_SECONDS,
                    )
                    if shortest is None:
                        raise AppError(404, "DISCONNECTED_NETWORK", "No directed path")
                    budget = sum(part.length for part in shortest) * (1 + args.detour / 100)
                except AppError as exc:
                    output.append({"pair": pair_index, "status": exc.code})
                    continue
                for departure in departure_times:
                    reference = exposure(shortest, departure, speed, timeline, weights, start[2])
                    output.append(
                        {
                            "pair": pair_index,
                            "departure": departure.isoformat(),
                            "mode": "shortest",
                            "status": "available",
                            "route": reference,
                            "distance_budget_m": budget,
                        }
                    )
                    for mode in MODES:
                        selected = objective(mode, preferences)
                        static_started = perf_counter()
                        static_parts, static_limited = search(
                            graph,
                            extra,
                            lambda arc, s=selected, d=departure: temporal_cost(
                                arc, d, speed, timeline, weights, s
                            ),
                            budget,
                            monotonic() + cfg.PURA_MAX_SEARCH_SECONDS,
                            constrained=True,
                        )
                        static_ms = (perf_counter() - static_started) * 1000
                        temporal_started = perf_counter()
                        temporal_parts, temporal_meta = await anyio.to_thread.run_sync(
                            lambda e=extra, d=departure, s=selected, b=budget: pura_search(
                                graph,
                                e,
                                d,
                                speed,
                                timeline,
                                weights,
                                s,
                                b,
                                datetime.now(UTC) + timedelta(seconds=cfg.PURA_MAX_SEARCH_SECONDS),
                                step=cfg.PURA_TIME_STEP_SECONDS,
                                max_labels=cfg.PURA_MAX_LABELS_PER_STATE,
                                max_total=cfg.PURA_MAX_TOTAL_LABELS,
                            )
                        )
                        temporal_ms = (perf_counter() - temporal_started) * 1000
                        record = {
                            "pair": pair_index,
                            "departure": departure.isoformat(),
                            "mode": mode,
                            "distance_budget_m": budget,
                            "static_selection_ms": static_ms,
                            "temporal_selection_ms": temporal_ms,
                            "static_search_limited": static_limited,
                            "temporal_search": temporal_meta,
                        }
                        if static_parts is None or temporal_parts is None:
                            record["status"] = "unavailable_comparison"
                        else:
                            evaluated_static = exposure(
                                static_parts, departure, speed, timeline, weights, start[2]
                            )
                            evaluated_temporal = exposure(
                                temporal_parts, departure, speed, timeline, weights, start[2]
                            )
                            record.update(
                                status="available",
                                static=evaluated_static,
                                temporal=evaluated_temporal,
                                comparison=comparison(evaluated_static, evaluated_temporal),
                            )
                        output.append(record)
        matched = [
            item
            for item in output
            if item.get("status") == "available" and item.get("mode") in MODES
        ]
        heat_changes = [
            item["comparison"]["experimental_heat_exposure_score_minutes_difference"]
            for item in matched
            if item["comparison"]["experimental_heat_exposure_score_minutes_difference"] is not None
        ]
        report = {
            "configuration": {
                "study_area": args.study_area,
                "dataset_id": version,
                "graph_nodes": len(graph.nodes),
                "directed_edges": len(graph.edges),
                "detour_percent": args.detour,
                "walking_speed_kmh": preferences["walking_speed_kmh"],
                "departures": [item.isoformat() for item in departure_times],
                "selection": "static values at departure versus PURA traversal-time values",
                "evaluation": "common PURA one-minute midpoint integration",
            },
            "forecast": {
                "fingerprint": timeline.fingerprint,
                "times": [item.isoformat() for item in timeline.times],
                "weather": weather.data.source.model_dump(mode="json"),
                "air_quality": pollution.data.source.model_dump(mode="json"),
            },
            "pairs": pairs,
            "results": output,
            "summary": {
                "attempted_pairs": len(pairs),
                "matched_comparisons": len(matched),
                "unavailable_comparisons": sum(
                    item.get("status") == "unavailable_comparison" for item in output
                ),
                "identical_routes": sum(item["comparison"]["identical_route"] for item in matched),
                "distinct_routes": sum(
                    not item["comparison"]["identical_route"] for item in matched
                ),
                "heat_difference_mean": mean(heat_changes) if heat_changes else None,
                "heat_difference_median": median(heat_changes) if heat_changes else None,
                "heat_improved": sum(change < 0 for change in heat_changes),
                "heat_equal": sum(change == 0 for change in heat_changes),
                "heat_worse": sum(change > 0 for change in heat_changes),
            },
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(json.dumps(report["summary"]))
    finally:
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--pairs", type=Path, default=Path("data/raw/routing-phase6/benchmark.json")
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/raw/routing-phase8/comparable-benchmark/results.json"),
    )
    parser.add_argument("--study-area", default="connaught-place")
    parser.add_argument("--limit", type=int, choices=range(1, 31), default=30)
    parser.add_argument("--detour", type=int, choices=range(0, 101), default=25)
    asyncio.run(benchmark(parser.parse_args()))


if __name__ == "__main__":
    main()
