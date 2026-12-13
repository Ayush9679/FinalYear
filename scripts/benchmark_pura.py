"""Read-only, reproducible bounded PURA experiment over Phase 6 coordinate pairs."""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, median
from time import perf_counter

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import make_engine
from app.core.exceptions import AppError
from app.schemas.environment import Point
from app.schemas.routing import PuraJourney
from app.services.environment import Environment
from app.services.routing.service import Routing


async def benchmark(args):
    cfg = get_settings()
    engine = make_engine(cfg, cfg.runtime_database_url())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with httpx.AsyncClient(timeout=cfg.HTTP_TIMEOUT) as client:
        service = Routing(cfg, sessions, Environment(client, cfg))
        try:
            phase6 = json.loads(args.pairs.read_text(encoding="utf-8"))
            pairs = phase6["pairs"][: args.limit]
            anchor = Point(**pairs[0]["origin"])
            weather, pollution = await asyncio.gather(
                service.environment.series("weather", anchor, current=False, hours=72),
                service.environment.series("air_quality", anchor, current=False, hours=72),
            )
            from app.services.routing.pura import from_series

            timeline = from_series(weather.data, pollution.data)
            departure = next(stamp for stamp in timeline.times if stamp >= datetime.now(UTC))
            frozen = (timeline, weather, pollution)
            rows = []
            for index, pair in enumerate(pairs):
                for mode in ("shortest", "heat", "pollution", "balanced", "personalized"):
                    started = perf_counter()
                    try:
                        response = await service.pura(
                            PuraJourney(
                                **pair,
                                study_area=args.study_area,
                                departure_time=departure,
                                mode=mode,
                                preferences={
                                    "heat_priority": 70,
                                    "pollution_priority": 20,
                                    "time_priority": 10,
                                    "max_detour_percent": 25,
                                },
                            ),
                            frozen_forecast=frozen,
                        )
                        route = response["route"]
                        rows.append(
                            {
                                "pair": index,
                                "mode": mode,
                                "status": response["status"],
                                "distance_m": route["distance_m"],
                                "duration_seconds": route["estimated_duration_seconds"],
                                "heat": route["experimental_heat_exposure_score_minutes"],
                                "pm25": route["modeled_pm25_exposure_ug_min_m3"],
                                "route_id": route["route_id"],
                                "expanded_labels": response["search"]["expanded_labels"],
                                "search_limited": response["search"]["limited"],
                                "runtime_ms": (perf_counter() - started) * 1000,
                            }
                        )
                    except AppError as error:
                        rows.append(
                            {
                                "pair": index,
                                "mode": mode,
                                "status": error.code,
                                "runtime_ms": (perf_counter() - started) * 1000,
                            }
                        )
            available = [row for row in rows if "route_id" in row]
            shortest = {
                row["pair"]: row["route_id"]
                for row in rows
                if row["mode"] == "shortest" and "route_id" in row
            }
            report = {
                "source_pairs": str(args.pairs),
                "attempted_pairs": len(pairs),
                "forecast_timeline_fingerprint": timeline.fingerprint,
                "forecast_valid_times": [stamp.isoformat() for stamp in timeline.times],
                "departure_time": departure.isoformat(),
                "provider": {
                    "weather": weather.data.source.model_dump(mode="json"),
                    "air_quality": pollution.data.source.model_dump(mode="json"),
                },
                "summary": {
                    "available_routes": len(available),
                    "identical_to_shortest": sum(
                        row["route_id"] == shortest.get(row["pair"]) for row in available
                    ),
                    "search_limited": sum(row.get("search_limited", False) for row in available),
                    "mean_runtime_ms": mean(row["runtime_ms"] for row in rows),
                    "median_runtime_ms": median(row["runtime_ms"] for row in rows),
                },
                "results": rows,
                "limitation": "Phase 6 static snapshot metrics are retained separately and are not numerically compared with this frozen forecast-time integration.",
            }
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
            print(json.dumps(report["summary"]))
        finally:
            await service.close()
    await engine.dispose()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--pairs", type=Path, default=Path("data/raw/routing-phase6/benchmark.json")
    )
    parser.add_argument(
        "--output", type=Path, default=Path("data/raw/routing-phase8/benchmark_pura.json")
    )
    parser.add_argument("--study-area", default="connaught-place")
    parser.add_argument("--limit", type=int, default=30, choices=range(1, 31))
    asyncio.run(benchmark(parser.parse_args()))


if __name__ == "__main__":
    main()
