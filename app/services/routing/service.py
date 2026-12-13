import asyncio
from datetime import UTC, datetime, timedelta
from functools import partial
from time import perf_counter
from uuid import UUID

import anyio

from app.core.exceptions import AppError
from app.repositories import routing
from app.schemas.environment import Point
from app.schemas.routing import Exposure, PuraJourney
from app.services.environment import EnvironmentCache
from app.services.risk.scoring import Weights
from app.services.routing.adaptation import decision
from app.services.routing.engine import (
    ALGORITHM,
    analyze,
    geometry,
    objective,
    overlay,
    plan,
    snap,
)
from app.services.routing.engine import (
    search as static_search,
)
from app.services.routing.graph import WGS84, Traversal, build_graph
from app.services.routing.pura import ALGORITHM as PURA_ALGORITHM
from app.services.routing.pura import (
    from_series,
)
from app.services.routing.pura import (
    search as pura_search,
)
from app.services.routing.pura import (
    summarize as pura_summarize,
)
from app.services.routing.transition import network_transition

DEFAULTS = {
    "heat_priority": 50,
    "pollution_priority": 50,
    "time_priority": 50,
    "uncertainty_priority": 50,
    "walking_speed_kmh": 4.0,
    "max_detour_percent": 25,
}


class Routing:
    def __init__(self, settings, sessions, environment=None):
        self.settings = settings
        self.sessions = sessions
        self.graphs = EnvironmentCache(settings.ROUTING_GRAPH_CACHE_MAX_ENTRIES, 0)
        self.risk = EnvironmentCache(6, 0)
        self.workers = anyio.CapacityLimiter(settings.ROUTING_MAX_CONCURRENT_SEARCHES)
        self.environment = environment

    async def close(self):
        await self.graphs.close()
        await self.risk.close()

    async def match_location(self, study_area, point, context=None):
        """Return bounded graph-wide snap candidates from the shared graph cache."""
        radius = min(
            self.settings.GEOSPATIAL_MAX_SNAP_DISTANCE_METERS,
            self.settings.ROUTING_MAX_SNAP_DISTANCE_METERS,
        )
        async with self.sessions() as db:
            manifest = await routing.dataset(db, study_area, None)
            version = manifest["version"]
            await routing.cover(db, version, point, "location")
            rows = await routing.nearest_candidates(db, version, point, radius, limit=8)

        async def get_graph():
            async with self.sessions() as db:
                values = await routing.load_rows(db, version)
            return await anyio.to_thread.run_sync(
                build_graph, values, manifest["settings"]["metric_crs"]
            )

        graph = (await self.graphs.get((study_area, version, ALGORITHM), 3600, get_graph)).data
        candidates = snap(graph, point, rows, radius)
        if not context:
            return candidates
        if context.get("dataset_id") not in (None, version):
            return []
        previous = context.get("coordinate")
        try:
            previous_edge = graph.edges.get(UUID(str(context["edge_id"])))
        except (KeyError, ValueError, TypeError):
            previous_edge = None
        if context.get("edge_id") and previous_edge is None:
            return []
        previous_fraction = context.get("fraction")
        elapsed = context.get("elapsed_seconds")
        budget = 100.0 if elapsed is None else min(500.0, 3.0 * max(0, elapsed) + 50.0)
        eligible = []
        for candidate in candidates:
            edge, fraction, matched, distance = candidate
            aliases = (
                graph.aliases.get(edge.physical, (edge,)) if hasattr(graph, "aliases") else (edge,)
            )
            directional = []
            for alias in aliases:
                alias_fraction = (
                    fraction
                    if not hasattr(alias, "coords") or alias.coords == edge.coords
                    else 1 - fraction
                )
                variant = (alias, alias_fraction, matched, distance)
                transition_distance = 0.0
                if previous_edge is not None and previous_fraction is not None:
                    transition_distance, status = network_transition(
                        graph,
                        (previous_edge, previous_fraction),
                        (alias, alias_fraction),
                        max_distance=budget,
                    )
                    if status != "reachable":
                        continue
                elif previous and WGS84.inv(*previous, *matched)[2] > budget:
                    continue
                heading_penalty = 0.0
                if previous and hasattr(alias, "coords") and WGS84.inv(*previous, *matched)[2] > 5:
                    observed_bearing = WGS84.inv(*previous, *matched)[0]
                    edge_bearing = WGS84.inv(*alias.coords[0], *alias.coords[-1])[0]
                    heading_penalty = abs((edge_bearing - observed_bearing + 180) % 360 - 180)
                continuity = 0 if alias.id == getattr(previous_edge, "id", None) else 1
                directional.append(
                    (
                        continuity if previous_edge else heading_penalty,
                        transition_distance,
                        str(alias.id),
                        variant,
                    )
                )
            if directional:
                selected = min(directional)[-1]
                eligible.append((distance, min(directional)[0], str(selected[0].id), selected))
        return [item[-1] for item in sorted(eligible)]

    async def evaluate_environmental_adaptation(
        self, request, route, latest, previous_fingerprint=None
    ):
        """Reevaluate remaining directed traversals and PURA on one provider bundle."""
        from uuid import UUID

        point = Point(**latest["matched_coordinate"])
        departure = datetime.now(UTC)
        weather, pollution = await asyncio.gather(
            self.environment.series("weather", point, current=False, hours=24),
            self.environment.series("air_quality", point, current=False, hours=24),
        )
        if weather.freshness != "fresh" or pollution.freshness != "fresh":
            return {"status": "stale_forecast"}
        timeline = from_series(weather.data, pollution.data)
        if timeline.fingerprint == previous_fingerprint:
            return {
                "status": "unchanged_forecast",
                "forecast_timeline_fingerprint": timeline.fingerprint,
            }
        if departure < timeline.times[0] or departure > timeline.times[-1]:
            return {"status": "invalid_forecast"}
        version = route["dataset_id"]
        graph = (
            await self.graphs.get(
                (request.study_area, version, ALGORITHM),
                3600,
                lambda: self._navigation_graph(version, request.study_area),
            )
        ).data
        traversals = route["route"].get("traversals") or []
        matched_id = latest.get("edge_id")
        matched_fraction = latest.get("fraction")
        if not traversals or matched_id is None or matched_fraction is None:
            return {"status": "remaining_path_unavailable"}
        position = next(
            (
                i
                for i, part in enumerate(traversals)
                if part["edge_id"] == matched_id
                and part["start"] <= matched_fraction <= part["end"]
            ),
            None,
        )
        if position is None:
            return {"status": "remaining_path_unavailable"}
        remainder = [
            Traversal(
                graph.edges[UUID(part["edge_id"])],
                matched_fraction if index == position else part["start"],
                part["end"],
            )
            for index, part in enumerate(traversals[position:], position)
            if part["end"] > (matched_fraction if index == position else part["start"])
        ]
        weights = Weights(
            thermal=self.settings.RISK_THERMAL_WEIGHT,
            solar=self.settings.RISK_SOLAR_WEIGHT,
            geography=self.settings.RISK_GEOGRAPHY_WEIGHT,
        )
        speed = (request.preferences.walking_speed_kmh or DEFAULTS["walking_speed_kmh"]) / 3.6
        current = pura_summarize(remainder, departure, speed, timeline, weights)
        current.update(
            estimated_duration_seconds=sum(part.length for part in remainder) / speed,
            traversals=[
                {"edge_id": str(part.edge.id), "start": part.start, "end": part.end}
                for part in remainder
            ],
        )
        updated = request.model_copy(update={"origin": point, "departure_time": departure})
        alternative = await self.pura(
            PuraJourney(**updated.model_dump()), frozen_forecast=(timeline, weather, pollution)
        )
        evaluation = decision(
            current,
            alternative["route"],
            alternative["effective_weights"],
            min_improvement_percent=self.settings.NAVIGATION_ENV_MIN_IMPROVEMENT_PERCENT,
            max_extra_time_percent=self.settings.NAVIGATION_ENV_MAX_EXTRA_TIME_PERCENT,
        )
        return evaluation | {
            "forecast_timeline_fingerprint": timeline.fingerprint,
            "_navigation_timeline": timeline,
            "forecast_retrieved_at": max(
                weather.data.source.retrieved_at, pollution.data.source.retrieved_at
            ).isoformat(),
            "replacement": alternative if evaluation["status"] == "replace" else None,
        }

    async def navigation_exposure_context(self, request, route):
        """Reuse cached directed graph and provider forecasts for ephemeral accounting."""
        point = request.origin
        weather, pollution = await asyncio.gather(
            self.environment.series("weather", point, current=False, hours=24),
            self.environment.series("air_quality", point, current=False, hours=24),
        )
        if weather.freshness != "fresh" or pollution.freshness != "fresh":
            return None
        graph = (
            await self.graphs.get(
                (request.study_area, route["dataset_id"], PURA_ALGORITHM),
                3600,
                lambda: self._navigation_graph(route["dataset_id"], request.study_area),
            )
        ).data
        return graph, from_series(weather.data, pollution.data)

    async def _navigation_graph(self, version, study_area):
        async with self.sessions() as db:
            manifest = await routing.dataset(db, study_area, version)
            rows = await routing.load_rows(db, version)
        return await anyio.to_thread.run_sync(
            build_graph, rows, manifest["settings"]["metric_crs"], limiter=self.workers
        )

    async def run(self, req, saved=None):
        cfg = self.settings
        preferences = DEFAULTS | (
            {key: getattr(saved, key) for key in DEFAULTS} if saved is not None else {}
        )
        preferences.update(req.preferences.model_dump(exclude_none=True))
        if not isinstance(req, Exposure) and req.mode == "personalized":
            if not sum(
                preferences[k] for k in ("heat_priority", "pollution_priority", "time_priority")
            ):
                raise AppError(
                    422,
                    "ZERO_ROUTING_WEIGHTS",
                    "At least one active routing priority must be positive.",
                )
        radius = min(cfg.GEOSPATIAL_MAX_SNAP_DISTANCE_METERS, cfg.ROUTING_MAX_SNAP_DISTANCE_METERS)
        async with self.sessions() as db:
            manifest = await routing.dataset(db, req.study_area, req.dataset_id)
            version = manifest["version"]
            snapshot = await routing.snapshot(
                db, version, req.snapshot_id, req.at, cfg.RISK_MAX_SNAPSHOT_AGE_SECONDS
            )
            if not isinstance(req, Exposure):
                a, b = req.origin, req.destination
                await routing.cover(db, version, a, "origin")
                await routing.cover(db, version, b, "destination")
                if (
                    WGS84.inv(a.longitude, a.latitude, b.longitude, b.latitude)[2]
                    > cfg.ROUTING_MAX_JOURNEY_METERS + 2 * radius
                ):
                    raise AppError(
                        422, "JOURNEY_LIMIT", "The requested walk exceeds the journey limit."
                    )
                starts = await routing.nearest_candidates(db, version, a, radius)
                ends = await routing.nearest_candidates(db, version, b, radius)

        async def get_graph():
            async with self.sessions() as db:
                rows = await routing.load_rows(db, version)
            return await anyio.to_thread.run_sync(
                build_graph, rows, manifest["settings"]["metric_crs"], limiter=self.workers
            )

        started = perf_counter()
        cached = await self.graphs.get((req.study_area, version, ALGORITHM), 3600, get_graph)
        graph_ms = (perf_counter() - started) * 1000
        graph = cached.data
        metrics = {}
        if snapshot and not snapshot["routing_stale"]:

            async def get_exposures():
                async with self.sessions() as db:
                    return await routing.exposures(db, snapshot, graph.edges)

            metrics = (await self.risk.get((version, snapshot["id"]), 3600, get_exposures)).data

        def work():
            if isinstance(req, Exposure):
                return analyze(
                    graph,
                    req,
                    metrics,
                    preferences,
                    version,
                    snapshot,
                    cfg.ROUTING_MAX_JOURNEY_METERS,
                )
            origins = snap(graph, a, starts, radius)
            destinations = snap(graph, b, ends, radius)
            return plan(
                graph, req, origins, destinations, metrics, preferences, version, snapshot, cfg
            )

        result = await anyio.to_thread.run_sync(work, limiter=self.workers)
        warnings = [
            "Static conditions are used for the whole walk.",
            "EHES is an experimental proxy.",
            "CAMS pollution is a shared modeled background.",
            "Snap proximity does not establish pedestrian access.",
            "Uncertainty and measured shade are inactive in this baseline.",
        ]
        if not snapshot or snapshot["routing_stale"]:
            warnings.append("Fresh exposure data is unavailable for this selection.")
        if result["status"] == "degraded":
            warnings.append(
                "The requested objective has limited coverage or search evidence. Inspect objective status and the recommended route."
            )
        return result | {
            "effective_preferences": preferences,
            "algorithm": ALGORITHM,
            "dataset_id": version,
            "study_area": req.study_area,
            "snapshot": (
                {
                    key: value
                    for key, value in snapshot.items()
                    if key
                    in {
                        "id",
                        "mode",
                        "generated_at",
                        "requested_at",
                        "sources",
                        "algorithm_version",
                        "attribution",
                        "routing_stale",
                    }
                }
                if snapshot
                else None
            ),
            "warnings": warnings,
            "graph_cache": cached.cache,
            "graph_access_ms": round(graph_ms, 2),
            "attribution": manifest["attribution"],
            "graph_counts": {"nodes": len(graph.nodes), "directed_edges": len(graph.edges)},
        }

    async def pura(self, req, saved=None, frozen_forecast=None):
        if not self.settings.PURA_ENABLED or self.environment is None:
            raise AppError(503, "PURA_DISABLED", "Forecast-based PURA routing is disabled.")
        now = datetime.now(UTC)
        departure = req.departure_time.astimezone(UTC)
        if not now - timedelta(minutes=30) <= departure <= now + timedelta(hours=70):
            raise AppError(
                422, "FORECAST_HORIZON", "Departure is outside the supported forecast horizon."
            )
        preferences = DEFAULTS | ({key: getattr(saved, key) for key in DEFAULTS} if saved else {})
        preferences.update(req.preferences.model_dump(exclude_none=True))
        radius = min(
            self.settings.GEOSPATIAL_MAX_SNAP_DISTANCE_METERS,
            self.settings.ROUTING_MAX_SNAP_DISTANCE_METERS,
        )
        async with self.sessions() as db:
            manifest = await routing.dataset(db, req.study_area, req.dataset_id)
            version = manifest["version"]
            await routing.cover(db, version, req.origin, "origin")
            await routing.cover(db, version, req.destination, "destination")
            starts = await routing.nearest_candidates(db, version, req.origin, radius)
            ends = await routing.nearest_candidates(db, version, req.destination, radius)

        async def get_graph():
            async with self.sessions() as db:
                rows = await routing.load_rows(db, version)
            return await anyio.to_thread.run_sync(
                build_graph, rows, manifest["settings"]["metric_crs"]
            )

        cached = await self.graphs.get((req.study_area, version, ALGORITHM), 3600, get_graph)
        graph = cached.data
        origins, destinations = (
            snap(graph, req.origin, starts, radius),
            snap(graph, req.destination, ends, radius),
        )
        if not origins or not destinations:
            raise AppError(
                404, "NO_ELIGIBLE_SNAP", "No pedestrian edge is available near an endpoint."
            )
        origin, destination = origins[0], destinations[0]
        extra = overlay(graph, origin, destination)
        deadline = datetime.now(UTC) + timedelta(seconds=self.settings.PURA_MAX_SEARCH_SECONDS)
        shortest, _ = static_search(
            graph, extra, lambda arc: arc.length, float("inf"), float("inf")
        )
        if shortest is None:
            raise AppError(
                404, "DISCONNECTED_NETWORK", "No directed path connects the snapped endpoints."
            )
        budget = sum(part.length for part in shortest) * (
            1 + preferences["max_detour_percent"] / 100
        )
        if frozen_forecast is None:
            horizon = min(72, max(2, int((departure - now).total_seconds() // 3600) + 4))
            weather, pollution = await asyncio.gather(
                self.environment.series("weather", req.origin, current=False, hours=horizon),
                self.environment.series("air_quality", req.origin, current=False, hours=horizon),
            )
            timeline = from_series(weather.data, pollution.data)
        else:
            timeline, weather, pollution = frozen_forecast
        weights = Weights(
            thermal=self.settings.RISK_THERMAL_WEIGHT,
            solar=self.settings.RISK_SOLAR_WEIGHT,
            geography=self.settings.RISK_GEOGRAPHY_WEIGHT,
        )
        requested = objective(req.mode, preferences)
        work = partial(
            pura_search,
            graph,
            extra,
            departure,
            preferences["walking_speed_kmh"] / 3.6,
            timeline,
            weights,
            requested,
            budget,
            deadline,
            step=self.settings.PURA_TIME_STEP_SECONDS,
            max_labels=self.settings.PURA_MAX_LABELS_PER_STATE,
            max_total=self.settings.PURA_MAX_TOTAL_LABELS,
        )
        parts, meta = await anyio.to_thread.run_sync(work, limiter=self.workers)
        if parts is None:
            raise AppError(
                503 if meta["limited"] else 404,
                "PURA_SEARCH_UNAVAILABLE",
                "No complete forecast-covered route was found.",
            )
        result = pura_summarize(
            parts, departure, preferences["walking_speed_kmh"] / 3.6, timeline, weights
        )
        result.update(
            route_id="pura-" + "-".join(str(part.edge.id) for part in parts),
            distance_m=sum(part.length for part in parts),
            estimated_duration_seconds=sum(part.length for part in parts)
            / (preferences["walking_speed_kmh"] / 3.6),
            geometry=geometry(parts, origin[2]),
            edge_ids=[str(part.edge.id) for part in parts],
            traversals=[
                {
                    "edge_id": str(part.edge.id),
                    "start": part.start,
                    "end": part.end,
                    "distance_m": part.length,
                }
                for part in parts
            ],
            uncertainty={
                "status": "uncertainty_unavailable",
                "reason": "No approved calibrated GeoAI model exists.",
            },
        )
        reference = pura_summarize(
            shortest, departure, preferences["walking_speed_kmh"] / 3.6, timeline, weights
        )
        reference.update(
            route_id="pura-" + "-".join(str(part.edge.id) for part in shortest),
            distance_m=sum(part.length for part in shortest),
            estimated_duration_seconds=sum(part.length for part in shortest)
            / (preferences["walking_speed_kmh"] / 3.6),
            geometry=geometry(shortest, origin[2]),
            edge_ids=[str(part.edge.id) for part in shortest],
        )

        def snapped(candidate, supplied):
            return {
                "original": supplied.model_dump(),
                "snapped": {"longitude": candidate[2][0], "latitude": candidate[2][1]},
                "off_network_distance_m": candidate[3],
                "edge_id": str(candidate[0].id),
                "fraction": candidate[1],
            }

        result["comparison"] = {
            "additional_distance_m": result["distance_m"] - reference["distance_m"],
            "detour_percent": (
                100 * (result["distance_m"] - reference["distance_m"]) / reference["distance_m"]
                if reference["distance_m"]
                else 0
            ),
        }
        return {
            "status": "degraded" if meta["limited"] else "available",
            "algorithm": PURA_ALGORITHM,
            "study_area": req.study_area,
            "dataset_id": version,
            "requested_mode": req.mode,
            "requested_preferences": preferences,
            "effective_weights": requested,
            "inactive_objectives": ["uncertainty"],
            "forecast_timeline_fingerprint": timeline.fingerprint,
            "forecast_sources": {
                "weather": weather.data.source.model_dump(mode="json"),
                "air_quality": pollution.data.source.model_dump(mode="json"),
            },
            "route": result,
            "shortest_reference": reference,
            "alternatives": [] if result["route_id"] == reference["route_id"] else [reference],
            "origin": snapped(origin, req.origin),
            "destination": snapped(destination, req.destination),
            "distance_budget_m": budget,
            "search": meta,
            "warnings": [
                "PURA is an approximate time-discretized forecast-based search.",
                "EHES is experimental; pollution is regional modeled background.",
                "Calibrated uncertainty optimization is unavailable.",
            ],
            "graph_cache": cached.cache,
        }

    async def pura_departures(self, req, saved=None):
        """Evaluate bounded samples against exactly one frozen provider bundle."""
        now = datetime.now(UTC)
        candidates = []
        at = req.departure_time
        while (
            at <= req.latest_departure_time
            and len(candidates) < self.settings.PURA_MAX_DEPARTURE_CANDIDATES
        ):
            candidates.append(at)
            at += timedelta(minutes=req.candidate_interval_minutes)
        if not candidates:
            raise AppError(422, "EMPTY_DEPARTURE_WINDOW", "No departure samples were generated.")
        horizon = min(
            72, max(2, int((candidates[-1].astimezone(UTC) - now).total_seconds() // 3600) + 6)
        )
        weather, pollution = await asyncio.gather(
            self.environment.series("weather", req.origin, current=False, hours=horizon),
            self.environment.series("air_quality", req.origin, current=False, hours=horizon),
        )
        frozen = (from_series(weather.data, pollution.data), weather, pollution)
        results = []
        unavailable = []
        for candidate in candidates:
            try:
                results.append(
                    await self.pura(
                        req.model_copy(update={"departure_time": candidate}), saved, frozen
                    )
                )
            except AppError as exc:
                unavailable.append({"departure_time": candidate.isoformat(), "code": exc.code})
        eligible = [
            item
            for item in results
            if item["route"]["experimental_heat_exposure_score_minutes"] is not None
        ]
        best = min(
            eligible,
            key=lambda item: (
                item["route"]["experimental_heat_exposure_score_minutes"],
                item["route"]["distance_m"],
            ),
            default=None,
        )
        return {
            "evaluated_departures": [candidate.isoformat() for candidate in candidates],
            "results": results,
            "unavailable_candidates": unavailable,
            "best_sampled_departure": best["route"]["departure_time"] if best else None,
            "recommendation": "minimum integrated experimental heat exposure among sampled departures; waiting time is reported but not added to walking exposure",
            "forecast_timeline_fingerprint": frozen[0].fingerprint,
            "limitations": [
                "Best is among evaluated samples; no intermediate route waiting is allowed."
            ],
        }
