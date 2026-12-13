"""Bounded simulated GPS replay over the genuine Connaught Place route.

Usage: .\\venv\\Scripts\\python.exe -m scripts.replay_navigation
Only the guarded isolated development database is used. Output contains metrics,
not access tokens or the simulated coordinate sequence.
"""

import argparse
import asyncio
import csv
import json
import random
import statistics
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from uuid import UUID

import httpx

import app.services.navigation as navigation_module
import app.services.routing.service as routing_service_module
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.main import create_app
from app.repositories import routing as routing_repository
from app.schemas.environment import Point
from app.services.routing.graph import WGS84

ORIGIN = {"latitude": 28.6315, "longitude": 77.2167}
DESTINATION = {"latitude": 28.6295, "longitude": 77.219}
SEED = 9019


def interpolate(coords, spacing_m=20):
    points = [coords[0]]
    for left, right in zip(coords, coords[1:], strict=False):
        bearing, _, length = WGS84.inv(*left, *right)
        count = max(1, round(length / spacing_m))
        points.extend(
            WGS84.fwd(*left, bearing, length * i / count)[:2] for i in range(1, count + 1)
        )
    return points


def fingerprint(value):
    return sha256(repr(value).encode()).hexdigest()


async def run(
    output,
    *,
    seed=SEED,
    spacing_m=20,
    observation_seconds=10,
    jitter_m=6,
    accuracy_m=5,
    walking_speed_kmh=4,
):
    settings = get_settings().model_copy(update={"ENVIRONMENT": "testing"})
    settings.migration_database_url()  # fail closed before any HTTP or provider call
    app = create_app(settings)
    randomizer = random.Random(seed)
    base = datetime.now(UTC)

    class ReplayClock(datetime):
        current = base

        @classmethod
        def now(cls, tz=None):
            return cls.current

    original_clock = navigation_module.datetime
    original_project = original_transition = original_candidates = None
    original_series = None
    navigation_module.datetime = ReplayClock
    scenarios = []
    latencies = {}
    http_codes = {}
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://replay"
            ) as client,
        ):
            for path in (
                "/health",
                "/ready",
                "/docs",
                "/openapi.json",
                "/api/v1/navigation/status",
            ):
                response = await client.get(path)
                http_codes[path] = response.status_code
            original_match = app.state.routing.match_location
            original_evaluate = app.state.routing.evaluate_environmental_adaptation
            original_account = app.state.navigation._account_location
            original_project = navigation_module.project_route
            original_transition = routing_service_module.network_transition
            original_candidates = routing_repository.nearest_candidates
            original_series = app.state.routing.environment.series
            original_pura = app.state.routing.pura
            original_start = app.state.navigation.start
            original_reroute = app.state.navigation.reroute

            def timed_sync(name, fn):
                def wrapped(*args, **kwargs):
                    started = perf_counter()
                    try:
                        return fn(*args, **kwargs)
                    finally:
                        latencies.setdefault(name, []).append((perf_counter() - started) * 1000)

                return wrapped

            def timed_async(name, fn):
                async def wrapped(*args, **kwargs):
                    started = perf_counter()
                    try:
                        return await fn(*args, **kwargs)
                    finally:
                        latencies.setdefault(name, []).append((perf_counter() - started) * 1000)

                return wrapped

            async def timed_match(*args, **kwargs):
                started = perf_counter()
                try:
                    return await original_match(*args, **kwargs)
                finally:
                    latencies.setdefault("graph_wide_match_ms", []).append(
                        (perf_counter() - started) * 1000
                    )

            async def timed_evaluate(*args, **kwargs):
                started = perf_counter()
                try:
                    return await original_evaluate(*args, **kwargs)
                finally:
                    latencies.setdefault("forecast_evaluation_ms", []).append(
                        (perf_counter() - started) * 1000
                    )

            def timed_account(*args, **kwargs):
                started = perf_counter()
                try:
                    return original_account(*args, **kwargs)
                finally:
                    latencies.setdefault("exposure_accounting_ms", []).append(
                        (perf_counter() - started) * 1000
                    )

            app.state.routing.match_location = timed_match
            app.state.routing.evaluate_environmental_adaptation = timed_evaluate
            app.state.navigation._account_location = timed_account
            navigation_module.project_route = timed_sync(
                "route_constrained_matching_ms", original_project
            )
            routing_service_module.network_transition = timed_sync(
                "topology_transition_validation_ms", original_transition
            )
            routing_repository.nearest_candidates = timed_async(
                "graph_candidate_retrieval_ms", original_candidates
            )

            async def timed_series(*args, **kwargs):
                started = perf_counter()
                try:
                    result = await original_series(*args, **kwargs)
                finally:
                    elapsed = (perf_counter() - started) * 1000
                    latencies.setdefault("forecast_provider_series_ms", []).append(elapsed)
                latencies.setdefault(f"forecast_provider_series_{result.cache}_ms", []).append(
                    elapsed
                )
                return result

            app.state.routing.environment.series = timed_series
            app.state.routing.pura = timed_async("forecast_route_search_ms", original_pura)
            app.state.navigation.start = timed_async(
                "navigation_creation_service_ms", original_start
            )

            async def timed_reroute(*args, **kwargs):
                reason = kwargs.get("reason", args[3] if len(args) > 3 else "manual")
                return await timed_async(f"{reason}_reroute_service_ms", original_reroute)(
                    *args, **kwargs
                )

            app.state.navigation.reroute = timed_reroute
            version = (await _dataset(app))["version"]
            started = perf_counter()
            graph = await app.state.routing._navigation_graph(version, "connaught-place")
            latencies.setdefault("graph_load_ms", []).append((perf_counter() - started) * 1000)
            graph_id = fingerprint(
                sorted((str(edge.id), edge.length) for edge in graph.edges.values())
            )
            choices = sorted(
                (
                    edge
                    for edge in graph.edges.values()
                    if edge.length >= 80
                    and WGS84.inv(*edge.coords[0], ORIGIN["longitude"], ORIGIN["latitude"])[2] < 250
                ),
                key=lambda edge: (
                    WGS84.inv(*edge.coords[0], ORIGIN["longitude"], ORIGIN["latitude"])[2],
                    -edge.length,
                ),
            )
            if not choices:
                raise RuntimeError("No suitable genuine pedestrian edge near public study point.")

            def alternatives(edge):
                bearing = WGS84.inv(*edge.coords[0], *edge.coords[-1])[0]
                return [
                    candidate
                    for candidate in graph.edges.values()
                    if candidate.u == edge.u
                    and candidate.id != edge.id
                    and candidate.length >= 70
                    and abs(
                        (WGS84.inv(*candidate.coords[0], *candidate.coords[-1])[0] - bearing + 180)
                        % 360
                        - 180
                    )
                    >= 45
                    and any(back.edge.v == edge.u for back in graph.outgoing.get(candidate.v, ()))
                ]

            def endpoints(edge):
                forward = WGS84.inv(*edge.coords[0], *edge.coords[1])[0]
                backward = WGS84.inv(*edge.coords[-1], *edge.coords[-2])[0]
                return (
                    WGS84.fwd(*edge.coords[0], forward, 5)[:2],
                    WGS84.fwd(*edge.coords[-1], backward, 5)[:2],
                )

            anchor = choices[0]
            async with app.state.sessions() as db:
                for possibility in choices:
                    if not alternatives(possibility):
                        continue
                    trial_start, trial_end = endpoints(possibility)
                    try:
                        await routing_repository.cover(
                            db,
                            version,
                            Point(longitude=trial_start[0], latitude=trial_start[1]),
                            "origin",
                        )
                        await routing_repository.cover(
                            db,
                            version,
                            Point(longitude=trial_end[0], latitude=trial_end[1]),
                            "destination",
                        )
                    except AppError:
                        continue
                    anchor = possibility
                    break
            start_xy, end_xy = endpoints(anchor)
            origin = {"longitude": start_xy[0], "latitude": start_xy[1]}
            destination = {"longitude": end_xy[0], "latitude": end_xy[1]}

            async def start(label, mode="balanced"):
                ReplayClock.current = base
                begun = perf_counter()
                response = await client.post(
                    "/api/v1/navigation/sessions",
                    json={
                        "origin": origin,
                        "destination": destination,
                        "study_area": "connaught-place",
                        "mode": mode,
                        "preferences": {"walking_speed_kmh": walking_speed_kmh},
                    },
                )
                latencies.setdefault("navigation_start_ms", []).append(
                    (perf_counter() - begun) * 1000
                )
                http_codes[f"{label}:start"] = response.status_code
                if response.status_code != 200:
                    raise RuntimeError(
                        f"Navigation start {response.status_code}: "
                        f"{response.json().get('error', {}).get('code', 'unknown')}"
                    )
                response.raise_for_status()
                data = response.json()
                return (
                    data["session_id"],
                    {"X-Navigation-Token": data["session_access_token"]},
                    data,
                )

            async def locate(label, ident, headers, xy, seconds, sequence, accuracy=accuracy_m):
                ReplayClock.current = base + timedelta(seconds=seconds)
                begun = perf_counter()
                response = await client.post(
                    f"/api/v1/navigation/sessions/{ident}/location",
                    headers=headers,
                    json={
                        "longitude": xy[0],
                        "latitude": xy[1],
                        "observed_at": ReplayClock.current.isoformat(),
                        "accuracy_m": accuracy,
                        "sequence": sequence,
                    },
                )
                latencies.setdefault("location_update_ms", []).append(
                    (perf_counter() - begun) * 1000
                )
                latencies.setdefault(f"{label}_location_ms", []).append(
                    (perf_counter() - begun) * 1000
                )
                http_codes.setdefault(f"{label}:location", response.status_code)
                return response

            ident, headers, created = await start("normal")
            route = created["route"]
            path = f"/api/v1/navigation/sessions/{ident}"
            points = interpolate(route["geometry"]["coordinates"], spacing_m=spacing_m)
            matches = []
            for index, point in enumerate(points):
                response = await locate(
                    "normal", ident, headers, point, index * observation_seconds, index
                )
                response.raise_for_status()
                matches.append(response.json())
            final = matches[-1]
            scenarios.append(
                {
                    "scenario": "normal_simulated_genuine_graph",
                    "observations": len(points),
                    "accepted": len(matches),
                    "ambiguous": sum(bool(s["latest_match"].get("ambiguous")) for s in matches),
                    "confirmed_deviations": sum(
                        s["latest_match"]["deviation"] == "OFF_ROUTE" for s in matches
                    ),
                    "reroutes": final["route_revision"] - 1,
                    "arrived": final["status"] == "ARRIVED",
                    "heat_coverage_percent": final["accumulated_exposure"]["coverage_percent"][
                        "heat"
                    ],
                    "status": "passed" if final["status"] == "ARRIVED" else "failed",
                }
            )
            started = perf_counter()
            http_codes["normal:state"] = (await client.get(path, headers=headers)).status_code
            latencies.setdefault("state_retrieval_ms", []).append((perf_counter() - started) * 1000)
            http_codes["normal:instructions"] = (
                await client.get(path + "/instructions", headers=headers)
            ).status_code
            http_codes["normal:unauthorized"] = (await client.get(path)).status_code
            http_codes["normal:duplicate"] = (
                (
                    await locate(
                        "normal",
                        ident,
                        headers,
                        points[-1],
                        (len(points) - 1) * observation_seconds,
                        len(points) - 1,
                    )
                ).status_code
                if final["status"] == "ACTIVE"
                else None
            )

            ident, headers, created = await start("noise")
            noise_states = []
            for index, point in enumerate(points[: min(8, len(points))]):
                bearing = randomizer.uniform(0, 360)
                distance = randomizer.uniform(0, jitter_m)
                noisy = WGS84.fwd(*point, bearing, distance)[:2]
                response = await locate(
                    "noise",
                    ident,
                    headers,
                    noisy,
                    index * observation_seconds,
                    index,
                    accuracy=max(accuracy_m, 10),
                )
                response.raise_for_status()
                noise_states.append(response.json())
            scenarios.append(
                {
                    "scenario": "seeded_gps_noise",
                    "observations": len(noise_states),
                    "accepted": len(noise_states),
                    "ambiguous": sum(
                        bool(s["latest_match"].get("ambiguous")) for s in noise_states
                    ),
                    "confirmed_deviations": sum(
                        s["latest_match"]["deviation"] == "OFF_ROUTE" for s in noise_states
                    ),
                    "reroutes": noise_states[-1]["route_revision"] - 1,
                    "arrived": noise_states[-1]["status"] == "ARRIVED",
                    "heat_coverage_percent": noise_states[-1]["accumulated_exposure"][
                        "coverage_percent"
                    ]["heat"],
                    "status": "passed" if noise_states[-1]["route_revision"] == 1 else "failed",
                }
            )

            ident, headers, created = await start("manual_reroute")
            point = points[min(2, len(points) - 2)]
            await locate("manual_reroute", ident, headers, point, 20, 1)
            ReplayClock.current = base + timedelta(seconds=20)
            begun = perf_counter()
            manual = await client.post(
                f"/api/v1/navigation/sessions/{ident}/reroute", headers=headers
            )
            latencies.setdefault("manual_reroute_ms", []).append((perf_counter() - begun) * 1000)
            http_codes["manual_reroute:request"] = manual.status_code
            scenarios.append(
                {
                    "scenario": "manual_reroute_genuine_forecast",
                    "observations": 1,
                    "accepted": 1,
                    "ambiguous": 0,
                    "confirmed_deviations": 0,
                    "reroutes": manual.json().get("route_revision", 1) - 1,
                    "arrived": False,
                    "heat_coverage_percent": manual.json()
                    .get("accumulated_exposure", {})
                    .get("coverage_percent", {})
                    .get("heat"),
                    "status": "passed"
                    if manual.status_code == 200 and manual.json()["route_revision"] == 2
                    else "failed",
                }
            )

            ident, headers, created = await start("forecast_refresh")
            await locate("forecast_refresh", ident, headers, points[0], 0, 1)
            app.state.navigation.sessions[UUID(ident)].last_forecast_check -= 601
            refreshed = await locate("forecast_refresh", ident, headers, points[1], 10, 2)
            http_codes["forecast_refresh:location"] = refreshed.status_code
            refresh_data = refreshed.json()
            scenarios.append(
                {
                    "scenario": "genuine_forecast_refresh",
                    "observations": 2,
                    "accepted": 2,
                    "ambiguous": 0,
                    "confirmed_deviations": 0,
                    "reroutes": refresh_data.get("route_revision", 1) - 1,
                    "arrived": False,
                    "heat_coverage_percent": refresh_data.get("accumulated_exposure", {})
                    .get("coverage_percent", {})
                    .get("heat"),
                    "forecast_status": refresh_data.get("forecast_status"),
                    "status": "passed"
                    if refreshed.status_code == 200
                    and refresh_data.get("forecast_status") != "not_checked"
                    else "failed",
                }
            )

            branches = alternatives(anchor)
            if branches:
                branch = sorted(branches, key=lambda edge: (-edge.length, str(edge.id)))[0]
                branch_points = interpolate(branch.coords, spacing_m=15)
                ident, headers, created = await start("connected_deviation", mode="fastest")
                states = []
                first = await locate("connected_deviation", ident, headers, points[0], 0, 1)
                states.append(first.json())
                for sequence, xy in enumerate(branch_points[3:6], 2):
                    response = await locate(
                        "connected_deviation", ident, headers, xy, sequence * 10, sequence
                    )
                    http_codes[f"connected_deviation:location_{sequence}"] = response.status_code
                    if response.status_code != 200:
                        break
                    states.append(response.json())
                last = states[-1]
                scenarios.append(
                    {
                        "scenario": "connected_network_deviation",
                        "observations": len(states),
                        "accepted": len(states),
                        "ambiguous": sum(bool(s["latest_match"].get("ambiguous")) for s in states),
                        "confirmed_deviations": sum(
                            s["latest_match"]["deviation"] == "OFF_ROUTE" for s in states
                        ),
                        "reroutes": last["route_revision"] - 1,
                        "reroute_status": last.get("rerouting_status"),
                        "arrived": last["status"] == "ARRIVED",
                        "heat_coverage_percent": last["accumulated_exposure"]["coverage_percent"][
                            "heat"
                        ],
                        "match_evidence": [
                            {
                                "method": s["latest_match"]["matching_method"],
                                "deviation": s["latest_match"]["deviation"],
                                "snapping_distance_m": round(
                                    s["latest_match"]["snapping_distance_m"], 1
                                ),
                                "eligible": s["latest_match"]["eligible"],
                            }
                            for s in states
                        ],
                        "status": "passed" if last["route_revision"] == 2 else "failed",
                    }
                )
            else:
                scenarios.append(
                    {
                        "scenario": "connected_network_deviation",
                        "observations": 0,
                        "accepted": 0,
                        "ambiguous": 0,
                        "confirmed_deviations": 0,
                        "reroutes": 0,
                        "arrived": False,
                        "heat_coverage_percent": None,
                        "status": "unavailable_no_reversible_branch_at_anchor",
                    }
                )

            ident, headers, created = await start("lifecycle")
            path = f"/api/v1/navigation/sessions/{ident}"
            first = await locate("lifecycle", ident, headers, points[0], 0, 1)
            duplicate = await locate("lifecycle", ident, headers, points[0], 0, 1)
            poor = await locate("lifecycle", ident, headers, points[0], 10, 2, accuracy=80)
            out_of_order = await locate("lifecycle", ident, headers, points[0], 5, 3)
            invalid = await client.post(path + "/location", headers=headers, json={})
            ReplayClock.current = base + timedelta(seconds=20)
            pause = await client.post(path + "/pause", headers=headers)
            ReplayClock.current = base + timedelta(seconds=30)
            resume = await client.post(path + "/resume", headers=headers)
            stop = await client.post(path + "/end", headers=headers)
            terminal = await client.post(path + "/resume", headers=headers)
            unauthorized = await client.post(path + "/pause")
            http_codes.update(
                {
                    "lifecycle:first": first.status_code,
                    "lifecycle:duplicate": duplicate.status_code,
                    "lifecycle:poor": poor.status_code,
                    "lifecycle:out_of_order": out_of_order.status_code,
                    "lifecycle:invalid": invalid.status_code,
                    "lifecycle:pause": pause.status_code,
                    "lifecycle:resume": resume.status_code,
                    "lifecycle:end": stop.status_code,
                    "lifecycle:terminal": terminal.status_code,
                    "lifecycle:unauthorized": unauthorized.status_code,
                }
            )
            data = stop.json()
            scenarios.append(
                {
                    "scenario": "duplicate_poor_accuracy_pause_resume_terminal",
                    "observations": 4,
                    "accepted": 2,
                    "ambiguous": 0,
                    "confirmed_deviations": 0,
                    "reroutes": 0,
                    "arrived": False,
                    "heat_coverage_percent": data["accumulated_exposure"]["coverage_percent"][
                        "heat"
                    ],
                    "status": "passed"
                    if all(
                        s == 200
                        for s in (
                            first.status_code,
                            duplicate.status_code,
                            poor.status_code,
                            pause.status_code,
                            resume.status_code,
                            stop.status_code,
                        )
                    )
                    and out_of_order.status_code == 409
                    and invalid.status_code == 422
                    and terminal.status_code == 409
                    and unauthorized.status_code == 404
                    else "failed",
                }
            )

            ident, headers, created = await start("stationary_pause")
            path = f"/api/v1/navigation/sessions/{ident}"
            await locate("stationary_pause", ident, headers, points[2], 0, 1)
            stationary = await locate("stationary_pause", ident, headers, points[2], 20, 2)
            ReplayClock.current = base + timedelta(seconds=25)
            paused = await client.post(path + "/pause", headers=headers)
            ReplayClock.current = base + timedelta(seconds=35)
            resumed = await client.post(path + "/resume", headers=headers)
            after = await locate("stationary_pause", ident, headers, points[3], 45, 3)
            summary = after.json()["accumulated_exposure"]
            scenarios.append(
                {
                    "scenario": "stationary_pause_resume",
                    "observations": 3,
                    "accepted": 3,
                    "ambiguous": 0,
                    "confirmed_deviations": 0,
                    "reroutes": 0,
                    "arrived": False,
                    "heat_coverage_percent": summary["coverage_percent"]["heat"],
                    "known_seconds": summary["known_duration_seconds"]["heat"],
                    "unknown_seconds": summary["unknown_duration_seconds"]["heat"],
                    "status": "passed"
                    if all(x.status_code == 200 for x in (stationary, paused, resumed, after))
                    and summary["known_duration_seconds"]["heat"] == 20
                    and summary["unknown_duration_seconds"]["heat"] >= 25
                    else "failed",
                }
            )

            ident, headers, created = await start("gap_recovery")
            await locate("gap_recovery", ident, headers, points[0], 0, 1)
            recovered = await locate("gap_recovery", ident, headers, points[1], 45, 2)
            gap_summary = recovered.json()["accumulated_exposure"]
            scenarios.append(
                {
                    "scenario": "long_gps_gap_recovery",
                    "observations": 2,
                    "accepted": 2,
                    "ambiguous": bool(recovered.json()["latest_match"].get("ambiguous")),
                    "confirmed_deviations": 0,
                    "reroutes": 0,
                    "arrived": False,
                    "heat_coverage_percent": gap_summary["coverage_percent"]["heat"],
                    "known_seconds": gap_summary["known_duration_seconds"]["heat"],
                    "unknown_seconds": gap_summary["unknown_duration_seconds"]["heat"],
                    "status": "passed"
                    if recovered.status_code == 200
                    and gap_summary["unknown_duration_seconds"]["heat"] == 45
                    else "failed",
                }
            )
            provenance = {
                "dataset_id": version,
                "graph_fingerprint": graph_id,
                "graph_nodes": len(graph.nodes),
                "directed_edges": len(graph.edges),
                "anchor_directed_edge_id": str(anchor.id),
                "route_fingerprint": fingerprint(route.get("traversals", [])),
                "forecast_timeline_fingerprint": created.get("forecast_timeline_fingerprint"),
            }
    finally:
        navigation_module.datetime = original_clock
        if original_project is not None:
            navigation_module.project_route = original_project
            routing_service_module.network_transition = original_transition
            routing_repository.nearest_candidates = original_candidates
        if original_series is not None:
            app.state.routing.environment.series = original_series
    output.mkdir(parents=True, exist_ok=True)
    config = {
        "seed": seed,
        "simulated": True,
        "spacing_m": spacing_m,
        "seconds_between_observations": observation_seconds,
        "jitter_m": jitter_m,
        "accuracy_m": accuracy_m,
        "walking_speed_kmh": walking_speed_kmh,
        "study_area": "connaught-place",
        "public_origin": origin,
        "public_destination": destination,
    }
    (output / "replay_config.json").write_text(json.dumps(config, indent=2))
    (output / "manifest.json").write_text(json.dumps(provenance, indent=2))
    (output / "replay_results.json").write_text(json.dumps(scenarios, indent=2))
    (output / "http_verification.json").write_text(json.dumps(http_codes, indent=2))
    (output / "exposure_summary.json").write_text(
        json.dumps(
            [
                {
                    "scenario": item["scenario"],
                    "heat_coverage_percent": item.get("heat_coverage_percent"),
                    "known_seconds": item.get("known_seconds"),
                    "unknown_seconds": item.get("unknown_seconds"),
                }
                for item in scenarios
            ],
            indent=2,
        )
    )
    (output / "rerouting_events.json").write_text(
        json.dumps(
            [
                {
                    "scenario": item["scenario"],
                    "accepted_reroutes": item["reroutes"],
                    "status": item.get("reroute_status"),
                }
                for item in scenarios
                if item["reroutes"] or item.get("reroute_status")
            ],
            indent=2,
        )
    )
    (output / "verification_summary.json").write_text(
        json.dumps(
            {
                "simulated_gps_on_genuine_graph": True,
                "scenario_count": len(scenarios),
                "passed_scenarios": sum(item["status"] == "passed" for item in scenarios),
                "http_statuses": http_codes,
                "live_provider_values_can_change_between_runs": True,
            },
            indent=2,
        )
    )
    performance = {
        name: {
            "count": len(values),
            "mean_ms": statistics.mean(values),
            "median_ms": statistics.median(values),
            "max_ms": max(values),
            "p95_ms": sorted(values)[int(0.95 * (len(values) - 1))] if len(values) >= 20 else None,
        }
        for name, values in latencies.items()
    }
    performance["timing_notes"] = {
        "clock": "Monotonic perf_counter wall time; milliseconds.",
        "inclusive": [
            "location_update_ms",
            "normal_location_ms",
            "navigation_start_ms",
            "manual_reroute_ms",
            "*_reroute_service_ms",
            "forecast_route_search_ms",
            "graph_wide_match_ms",
        ],
        "components": [
            "graph_candidate_retrieval_ms",
            "topology_transition_validation_ms",
            "route_constrained_matching_ms",
            "exposure_accounting_ms",
            "forecast_evaluation_ms",
            "forecast_provider_series_ms",
        ],
        "interpretation": "Component timings occur inside some inclusive HTTP/service timings and must not be summed with them. Forecast provider series timings include cache lookup and provider response handling; route search remains inclusive, and forecast_evaluation_ms measures adaptation comparison separately.",
    }
    (output / "performance_results.json").write_text(json.dumps(performance, indent=2))
    with (output / "scenario_metrics.csv").open("w", newline="") as file:
        writer = csv.DictWriter(
            file, fieldnames=sorted(set().union(*(s.keys() for s in scenarios)))
        )
        writer.writeheader()
        writer.writerows(scenarios)
    with (output / "matching_metrics.csv").open("w", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=[
                "scenario",
                "observation_index",
                "method",
                "deviation",
                "snapping_distance_m",
                "eligible",
            ],
        )
        writer.writeheader()
        for item in scenarios:
            for index, evidence in enumerate(item.get("match_evidence", [])):
                writer.writerow(
                    {"scenario": item["scenario"], "observation_index": index} | evidence
                )
    return scenarios, http_codes, performance


async def _dataset(app):
    from app.repositories import routing

    async with app.state.sessions() as db:
        return await routing.dataset(db, "connaught-place", None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("data/raw/navigation-phase9"))
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--spacing-m", type=float, default=20)
    parser.add_argument("--observation-seconds", type=float, default=10)
    parser.add_argument("--jitter-m", type=float, default=6)
    parser.add_argument("--accuracy-m", type=float, default=5)
    parser.add_argument("--walking-speed-kmh", type=float, default=4)
    args = parser.parse_args()
    if not 5 <= args.spacing_m <= 50 or not 2 <= args.observation_seconds <= 30:
        parser.error("Spacing must be 5–50 m and interval 2–30 s.")
    if not 0 <= args.jitter_m <= 20 or not 1 <= args.accuracy_m <= 20:
        parser.error("Jitter must be 0–20 m and accuracy 1–20 m.")
    if not 0.5 <= args.walking_speed_kmh <= 10:
        parser.error("Walking speed must be 0.5–10 km/h.")
    scenarios, codes, performance = asyncio.run(
        run(
            args.output,
            seed=args.seed,
            spacing_m=args.spacing_m,
            observation_seconds=args.observation_seconds,
            jitter_m=args.jitter_m,
            accuracy_m=args.accuracy_m,
            walking_speed_kmh=args.walking_speed_kmh,
        )
    )
    print(
        json.dumps(
            {"scenarios": scenarios, "http_statuses": codes, "performance": performance}, indent=2
        )
    )
    if any(item["status"] != "passed" for item in scenarios):
        raise SystemExit(1)
