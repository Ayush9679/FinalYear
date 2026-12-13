"""Deterministic forecast adaptation policy and navigation state tests."""

from datetime import UTC, datetime
from types import SimpleNamespace

from app.schemas.navigation import Start
from app.services.navigation import Navigation
from app.services.routing.adaptation import decision

WEIGHTS = {"heat": 0.5, "pollution": 0.4, "time": 0.1}


def route(heat=100, pm=100, seconds=600, edge="a"):
    return {
        "experimental_heat_exposure_score_minutes": heat,
        "modeled_pm25_exposure_ug_min_m3": pm,
        "estimated_duration_seconds": seconds,
        "traversals": [{"edge_id": edge, "start": 0, "end": 1}],
    }


def test_comparable_forecast_decision_thresholds_and_missing_values():
    assert decision(route(), route(edge="a"), WEIGHTS)["status"] == "identical_route"
    assert (
        decision(route(), route(heat=98, edge="b"), WEIGHTS)["status"] == "insufficient_improvement"
    )
    assert decision(route(), route(heat=50, pm=50, edge="b"), WEIGHTS)["status"] == "replace"
    assert (
        decision(route(), route(heat=20, pm=20, seconds=800, edge="b"), WEIGHTS)["status"]
        == "excess_travel_time"
    )
    assert decision(route(pm=None), route(edge="b"), WEIGHTS)["improvement_percent"] is None
    assert decision(route(), route(heat=120, edge="b"), WEIGHTS)["improvement_percent"] < 0


class Routing:
    def __init__(self):
        self.calls = 0
        self.result = {"status": "identical_route", "forecast_timeline_fingerprint": "fresh"}

    async def pura(self, request, saved):
        return {
            "dataset_id": "fixture",
            "route": {
                "distance_m": 100,
                "geometry": {"type": "LineString", "coordinates": [[77, 28], [77.001, 28]]},
                "uncertainty": {"status": "unavailable"},
            },
        }

    async def evaluate_environmental_adaptation(
        self, request, current, latest, previous_fingerprint
    ):
        self.calls += 1
        return self.result


async def test_refresh_interval_replacement_and_preserved_request():
    routing = Routing()
    nav = Navigation(routing, SimpleNamespace(NAVIGATION_FORECAST_REFRESH_SECONDS=600))
    await nav.start(
        Start(
            origin={"latitude": 28, "longitude": 77},
            destination={"latitude": 28, "longitude": 77.001},
            study_area="fixture",
            preferences={"heat_priority": 80},
        )
    )
    session = nav.sessions[next(iter(nav.sessions))]
    session.latest = {
        "quality": "good",
        "ambiguous": False,
        "matched_coordinate": {"longitude": 77, "latitude": 28},
        "edge_id": "edge",
        "fraction": 0.5,
    }
    session.last_observed = datetime.now(UTC)
    assert (await nav._refresh_environment(session))["forecast_status"] == "not_checked"
    session.last_forecast_check -= 601
    state = await nav._refresh_environment(session)
    assert state["forecast_status"] == "identical_route" and routing.calls == 1
    assert (await nav._refresh_environment(session))["route_revision"] == 1
    routing.result = {
        "status": "replace",
        "forecast_timeline_fingerprint": "new",
        "replacement": await routing.pura(None, None),
    }
    session.last_forecast_check -= 601
    state = await nav._refresh_environment(session)
    assert state["route_revision"] == 2
    assert state["latest_match"]["rerouting_reason"] == "environmental_adaptation"
    assert session.request.destination.longitude == 77.001
    assert session.request.preferences.heat_priority == 80


async def test_provider_failure_and_paused_session_keep_route():
    routing = Routing()
    nav = Navigation(routing, SimpleNamespace(NAVIGATION_FORECAST_REFRESH_SECONDS=600))
    await nav.start(
        Start(
            origin={"latitude": 28, "longitude": 77},
            destination={"latitude": 28, "longitude": 77.001},
            study_area="fixture",
        )
    )
    session = nav.sessions[next(iter(nav.sessions))]
    session.latest = {"quality": "good", "matched_coordinate": {"longitude": 77, "latitude": 28}}
    routing.result = {"status": "stale_forecast"}
    session.last_forecast_check -= 601
    assert (await nav._refresh_environment(session))["forecast_status"] == "stale_forecast"
    session.status = "PAUSED"
    session.last_forecast_check -= 601
    assert (await nav._refresh_environment(session))["route_revision"] == 1
