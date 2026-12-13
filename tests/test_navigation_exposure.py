"""Synthetic observation-time exposure correctness fixtures."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.schemas.navigation import Location, Start
from app.services.navigation import Navigation
from app.services.routing.exposure import Accounting, Match, estimate, interval_parts
from app.services.routing.graph import Traversal
from app.services.routing.pura import Timeline

EDGE = UUID(int=1)


class Routing:
    def __init__(self):
        self.edge = SimpleNamespace(id=EDGE, length=100.0, u=1, v=2)
        self.graph = SimpleNamespace(edges={EDGE: self.edge})
        now = datetime.now(UTC)
        self.timeline = Timeline(
            (now - timedelta(hours=1), now + timedelta(hours=1)), ({}, {}), ({}, {}), "bundle-a"
        )

    async def pura(self, request, saved):
        return {
            "dataset_id": "synthetic",
            "route": {
                "distance_m": 100,
                "geometry": {"type": "LineString", "coordinates": [[77, 28], [77.001, 28]]},
                "traversals": [{"edge_id": str(EDGE), "start": 0, "end": 1, "distance_m": 100}],
                "uncertainty": {},
            },
        }

    async def navigation_exposure_context(self, request, route):
        return self.graph, self.timeline


def point(fraction, stamp, sequence, accuracy=5):
    return Location(
        latitude=28,
        longitude=77 + fraction / 1000,
        observed_at=stamp,
        accuracy_m=accuracy,
        sequence=sequence,
    )


@pytest.fixture
def synthetic(monkeypatch):
    routing = Routing()
    monkeypatch.setattr(
        "app.services.routing.exposure.position",
        lambda edge, graph, point: (
            (point.longitude - 77) * 1000,
            (point.longitude, point.latitude),
            abs(point.latitude - 28) * 111000,
        ),
    )
    monkeypatch.setattr(
        "app.services.routing.pura.edge_intensities",
        lambda edge, at, timeline, weights: (60.0, 120.0, 80.0, {}),
    )
    return routing


async def begin(routing):
    nav = Navigation(routing, SimpleNamespace(NAVIGATION_EXPOSURE_MAX_GAP_SECONDS=30))
    state = await nav.start(
        Start(
            origin={"latitude": 28, "longitude": 77},
            destination={"latitude": 28, "longitude": 77.001},
            study_area="synthetic",
        )
    )
    return nav, state["session_id"], state["session_access_token"]


async def test_constant_heat_pm25_pm10_and_actual_elapsed_time(synthetic):
    nav, ident, token = await begin(synthetic)
    now = datetime.now(UTC)
    await nav.location(ident, None, token, point(0.1, now - timedelta(seconds=30), 1))
    result = await nav.location(ident, None, token, point(0.4, now, 2))
    totals = result["accumulated_exposure"]["known_partial_totals"]
    assert totals == pytest.approx({"heat": 30, "pm25": 60, "pm10": 40})
    assert result["accumulated_exposure"]["elapsed_tracked_seconds"] == 30
    assert result["accumulated_exposure"]["forecast_provenance_seconds"] == {"bundle-a": 30}


async def test_stationary_twenty_seconds_and_duplicate(synthetic):
    nav, ident, token = await begin(synthetic)
    now = datetime.now(UTC)
    await nav.location(ident, None, token, point(0.4, now - timedelta(seconds=20), 1))
    result = await nav.location(ident, None, token, point(0.4, now, 2))
    assert result["accumulated_exposure"]["known_partial_totals"] == pytest.approx(
        {"heat": 20, "pm25": 40, "pm10": 80 / 3}
    )
    assert result["accumulated_exposure"]["last_interval"]["duration_seconds"] == 20
    again = await nav.location(ident, None, token, point(0.4, now, 2))
    assert again["accumulated_exposure"] == result["accumulated_exposure"]


def test_missing_heat_keeps_partial_pm25(monkeypatch, synthetic):
    monkeypatch.setattr(
        "app.services.routing.pura.edge_intensities",
        lambda edge, at, timeline, weights: (None, 120.0, None, {}),
    )
    start = datetime.now(UTC) - timedelta(seconds=30)
    values, _ = estimate([Traversal(synthetic.edge, 0.1, 0.4)], start, 30, synthetic.timeline, None)
    state = Accounting(cursor=start)
    state.record(start + timedelta(seconds=30), values, "missing_environment", "bundle-a")
    summary = state.summary()
    assert summary["known_partial_totals"] == pytest.approx({"heat": 0, "pm25": 60, "pm10": 0})
    assert summary["complete_journey_totals"]["heat"] is None
    assert summary["complete_journey_totals"]["pm25"] == pytest.approx(60)
    assert summary["complete_journey_totals"]["pm10"] is None
    assert summary["unknown_duration_seconds"] == {"heat": 30, "pm25": 0, "pm10": 30}


def test_directed_reconstruction_and_reverse_rejection(synthetic):
    route = {"traversals": [{"edge_id": str(EDGE), "start": 0, "end": 1}]}
    a = Match(str(EDGE), 0.2, 0, 20, 0)
    b = Match(str(EDGE), 0.5, 0, 50, 0)
    assert interval_parts(synthetic.graph, route, a, b)[0].length == pytest.approx(30)
    assert interval_parts(synthetic.graph, route, b, a) is None


def test_time_varying_intensity_uses_midpoint_intervals(monkeypatch, synthetic):
    start = datetime.now(UTC) - timedelta(minutes=2)
    monkeypatch.setattr(
        "app.services.routing.pura.edge_intensities",
        lambda edge, at, timeline, weights: (
            60 if at < start + timedelta(minutes=1) else 120,
            120 if at < start + timedelta(minutes=1) else 240,
            None,
            {},
        ),
    )
    values, _ = estimate([Traversal(synthetic.edge)], start, 120, synthetic.timeline, None)
    assert values[0] == pytest.approx(180)
    assert values[1] == pytest.approx(360)
    assert values[2] is None


async def test_long_gap_and_poor_accuracy_are_unknown(synthetic):
    nav, ident, token = await begin(synthetic)
    now = datetime.now(UTC)
    await nav.location(ident, None, token, point(0.1, now - timedelta(seconds=70), 1))
    result = await nav.location(ident, None, token, point(0.3, now - timedelta(seconds=20), 2))
    assert result["accumulated_exposure"]["unknown_duration_seconds"]["heat"] == 50
    result = await nav.location(ident, None, token, point(0.3, now, 3, accuracy=60))
    assert result["accumulated_exposure"]["elapsed_tracked_seconds"] == 70
    assert result["accumulated_exposure"]["known_partial_totals"]["heat"] == 0


async def test_manual_reroute_preserves_completed_exposure(synthetic):
    nav, ident, token = await begin(synthetic)
    now = datetime.now(UTC)
    await nav.location(ident, None, token, point(0.1, now - timedelta(seconds=30), 1))
    await nav.location(ident, None, token, point(0.4, now, 2))
    session = nav.sessions[UUID(ident)]
    session.latest.update(edge_id=str(EDGE), fraction=0.4)
    result = await nav.reroute(ident, None, token)
    assert result["route_revision"] == 2
    assert result["accumulated_exposure"]["known_partial_totals"]["heat"] == pytest.approx(30)
    assert session.exposure.previous is None


async def test_pause_resume_counts_unknown_and_keeps_totals(synthetic):
    nav, ident, token = await begin(synthetic)
    now = datetime.now(UTC)
    await nav.location(ident, None, token, point(0.1, now - timedelta(seconds=30), 1))
    await nav.location(ident, None, token, point(0.4, now, 2))
    await nav.transition(ident, None, token, "PAUSED")
    result = await nav.transition(ident, None, token, "ACTIVE")
    assert result["accumulated_exposure"]["known_partial_totals"]["heat"] == pytest.approx(30)
    assert nav.sessions[UUID(ident)].exposure.previous is None


def test_connected_edges_use_elapsed_time_and_exact_partials(synthetic):
    other = SimpleNamespace(id=UUID(int=2), length=60.0, u=2, v=3)
    synthetic.graph.edges[other.id] = other
    route = {
        "traversals": [
            {"edge_id": str(EDGE), "start": 0, "end": 1},
            {"edge_id": str(other.id), "start": 0, "end": 1},
        ]
    }
    before = Match(str(EDGE), 0.8, 0, 80, 0)
    after = Match(str(other.id), 0.5, 1, 130, 0)
    parts = interval_parts(synthetic.graph, route, before, after)
    assert [part.length for part in parts] == pytest.approx([20, 30])
    values, _ = estimate(parts, datetime.now(UTC), 25, synthetic.timeline, None)
    assert values == pytest.approx((25, 50, 100 / 3))
    other.u = 9
    assert interval_parts(synthetic.graph, route, before, after) is None


async def test_concurrent_duplicate_is_counted_once(synthetic):
    nav, ident, token = await begin(synthetic)
    now = datetime.now(UTC)
    await nav.location(ident, None, token, point(0.1, now - timedelta(seconds=30), 1))
    observation = point(0.4, now, 2)
    first, second = await asyncio.gather(
        nav.location(ident, None, token, observation),
        nav.location(ident, None, token, observation),
    )
    assert first["accumulated_exposure"]["known_partial_totals"]["heat"] == pytest.approx(30)
    assert second["accumulated_exposure"]["elapsed_tracked_seconds"] == 30


async def test_forecast_bundle_switch_keeps_completed_values(synthetic):
    nav, ident, token = await begin(synthetic)
    now = datetime.now(UTC)
    await nav.location(ident, None, token, point(0.1, now - timedelta(seconds=30), 1))
    await nav.location(ident, None, token, point(0.4, now, 2))
    session = nav.sessions[UUID(ident)]
    prior = session.exposure.summary()
    session.exposure_timeline = Timeline(
        synthetic.timeline.times,
        synthetic.timeline.weather,
        synthetic.timeline.pollution,
        "bundle-b",
    )
    session.exposure.previous = None
    assert session.exposure.summary() == prior
    assert session.exposure.provenance == {"bundle-a": 30}


async def test_cancel_finalizes_unknown_and_rejects_location(synthetic):
    from app.core.exceptions import AppError

    nav, ident, token = await begin(synthetic)
    await nav.location(ident, None, token, point(0.1, datetime.now(UTC) - timedelta(seconds=5), 1))
    result = await nav.transition(ident, None, token, "CANCELLED")
    assert result["status"] == "CANCELLED"
    assert result["accumulated_exposure"]["unknown_duration_seconds"]["heat"] > 0
    with pytest.raises(AppError):
        await nav.location(ident, None, token, point(0.2, datetime.now(UTC), 2))


async def test_integrated_journey_exact_known_unknown_reroute_pause_and_arrival(
    monkeypatch, synthetic
):
    import app.services.navigation as navigation_module

    origin = datetime.now(UTC)

    class Clock(datetime):
        current = origin

        @classmethod
        def now(cls, tz=None):
            return cls.current

    monkeypatch.setattr(navigation_module, "datetime", Clock)
    nav, ident, token = await begin(synthetic)

    async def submit(seconds, fraction, sequence, accuracy=5):
        Clock.current = origin + timedelta(seconds=seconds)
        return await nav.location(
            ident, None, token, point(fraction, Clock.current, sequence, accuracy)
        )

    await submit(0, 0.1, 1)
    await submit(30, 0.4, 2)
    await submit(50, 0.4, 3)
    await submit(50, 0.4, 3)  # duplicate
    await submit(60, 0.4, 4, accuracy=60)
    await submit(100, 0.5, 5)  # gap exceeds reconstruction policy
    session = nav.sessions[UUID(ident)]
    session.latest.update(edge_id=str(EDGE), fraction=0.5)
    rerouted = await nav.reroute(ident, None, token)
    assert rerouted["route_revision"] == 2
    session.exposure_timeline = Timeline(
        synthetic.timeline.times,
        synthetic.timeline.weather,
        synthetic.timeline.pollution,
        "bundle-b",
    )
    session.exposure.previous = None
    Clock.current = origin + timedelta(seconds=110)
    await nav.transition(ident, None, token, "PAUSED")
    Clock.current = origin + timedelta(seconds=120)
    await nav.transition(ident, None, token, "ACTIVE")
    final = await submit(130, 1.0, 6)
    summary = final["accumulated_exposure"]
    assert final["status"] == "ARRIVED"
    assert summary["elapsed_tracked_seconds"] == 130
    assert summary["known_partial_totals"] == pytest.approx(
        {"heat": 50, "pm25": 100, "pm10": 200 / 3}
    )
    assert summary["unknown_duration_seconds"] == {"heat": 80, "pm25": 80, "pm10": 80}
    assert summary["coverage_percent"]["heat"] == pytest.approx(100 * 50 / 130)
    assert summary["forecast_provenance_seconds"] == {"bundle-a": 50}


async def test_automatic_deviation_reroute_preserves_exposure(synthetic):
    async def match_location(study_area, point, context):
        return [(SimpleNamespace(id=UUID(int=2)), 0.5, (point.longitude, point.latitude), 0.0)]

    synthetic.match_location = match_location
    nav, ident, token = await begin(synthetic)
    now = datetime.now(UTC)
    await nav.location(ident, None, token, point(0.1, now - timedelta(seconds=30), 1))
    await nav.location(ident, None, token, point(0.4, now, 2))
    completed = nav.sessions[UUID(ident)].exposure.totals["heat"]
    for index, seconds in enumerate((5, 11, 17), 3):
        observation = point(0.4, now + timedelta(seconds=seconds), index)
        observation.latitude = 28.001
        result = await nav.location(ident, None, token, observation)
    assert result["route_revision"] == 2
    assert result["latest_match"]["rerouting_reason"] == "automatic_deviation"
    assert result["accumulated_exposure"]["known_partial_totals"]["heat"] == completed


async def test_environmental_adaptation_preserves_exposure_and_switches_bundle(synthetic):
    async def evaluation(request, route, latest, previous_fingerprint):
        return {
            "status": "replace",
            "forecast_timeline_fingerprint": "bundle-b",
            "_navigation_timeline": Timeline(
                synthetic.timeline.times,
                synthetic.timeline.weather,
                synthetic.timeline.pollution,
                "bundle-b",
            ),
            "replacement": await synthetic.pura(request, None),
        }

    synthetic.evaluate_environmental_adaptation = evaluation
    nav, ident, token = await begin(synthetic)
    now = datetime.now(UTC)
    await nav.location(ident, None, token, point(0.1, now - timedelta(seconds=30), 1))
    await nav.location(ident, None, token, point(0.4, now, 2))
    session = nav.sessions[UUID(ident)]
    before = session.exposure.summary()
    session.last_forecast_check -= 601
    result = await nav._refresh_environment(session)
    assert result["route_revision"] == 2
    assert result["forecast_timeline_fingerprint"] == "bundle-b"
    assert result["accumulated_exposure"] == before
    assert result["latest_match"]["rerouting_reason"] == "environmental_adaptation"


async def test_forecast_horizon_exhaustion_is_unknown(monkeypatch, synthetic):
    old = datetime.now(UTC) - timedelta(hours=2)
    synthetic.timeline = Timeline((old, old + timedelta(hours=1)), ({}, {}), ({}, {}), "expired")
    monkeypatch.setattr(
        "app.services.routing.pura.edge_intensities",
        lambda edge, at, timeline, weights: (
            *([None] * 3 if at > timeline.times[-1] else [60, 120, 80]),
            {},
        ),
    )
    nav, ident, token = await begin(synthetic)
    now = datetime.now(UTC)
    await nav.location(ident, None, token, point(0.1, now - timedelta(seconds=30), 1))
    result = await nav.location(ident, None, token, point(0.4, now, 2))
    summary = result["accumulated_exposure"]
    assert summary["complete_journey_totals"] == {"heat": None, "pm25": None, "pm10": None}
    assert summary["unknown_duration_seconds"] == {"heat": 30, "pm25": 30, "pm10": 30}
