"""Synthetic GPS and PURA fixtures for automatic deviation behavior."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.core.exceptions import AppError
from app.schemas.navigation import Location, Start
from app.services.navigation import Navigation


class Routing:
    def __init__(self):
        self.calls = []
        self.fail = False

    async def pura(self, request, saved):
        self.calls.append(request)
        if self.fail:
            raise AppError(503, "FORECAST_UNAVAILABLE", "Forecast unavailable.")
        return {
            "route": {
                "distance_m": 100,
                "geometry": {"type": "LineString", "coordinates": [[77, 28], [77.001, 28]]},
                "uncertainty": {"status": "unavailable"},
            }
        }

    async def match_location(self, study, point, context):
        edge = SimpleNamespace(id=UUID(int=4))
        return [(edge, 0.5, (point.longitude, point.latitude), 0.0)]


def observation(seconds, sequence, *, accuracy=5, latitude=28.001):
    return Location(
        latitude=latitude,
        longitude=77.0005,
        observed_at=datetime.now(UTC) - timedelta(seconds=30 - seconds),
        accuracy_m=accuracy,
        sequence=sequence,
    )


async def setup():
    routing = Routing()
    nav = Navigation(routing, SimpleNamespace())
    started = await nav.start(
        Start(
            origin={"latitude": 28, "longitude": 77},
            destination={"latitude": 28, "longitude": 77.001},
            study_area="fixture",
            preferences={"heat_priority": 80},
        )
    )
    return nav, routing, started["session_id"], started["session_access_token"]


async def test_confirmed_deviation_reroutes_once_and_preserves_request():
    nav, routing, ident, token = await setup()
    first = await nav.location(ident, None, token, observation(0, 1))
    assert first["latest_match"]["deviation"] == "POSSIBLY_OFF_ROUTE"
    assert first["route_revision"] == 1
    second = await nav.location(ident, None, token, observation(6, 2))
    assert second["route_revision"] == 1
    third = await nav.location(ident, None, token, observation(12, 3))
    assert third["route_revision"] == 2
    assert third["latest_match"]["rerouting_reason"] == "automatic_deviation"
    assert len(routing.calls) == 2
    assert routing.calls[-1].destination.longitude == 77.001
    assert routing.calls[-1].preferences.heat_priority == 80
    assert routing.calls[-1].origin.latitude == pytest.approx(28.001)
    assert third["instructions"][0]["id"].startswith("2-")


async def test_noise_duplicate_poor_accuracy_and_cooldown():
    nav, routing, ident, token = await setup()
    first = await nav.location(ident, None, token, observation(0, 1))
    duplicate = await nav.location(ident, None, token, observation(0, 1))
    assert duplicate["route_revision"] == first["route_revision"]
    uncertain = await nav.location(ident, None, token, observation(6, 2, accuracy=80))
    assert uncertain["latest_match"]["deviation"] == "LOCATION_UNCERTAIN"
    for second, sequence in ((12, 3), (18, 4), (24, 5)):
        result = await nav.location(ident, None, token, observation(second, sequence))
    assert result["route_revision"] == 2
    assert len(routing.calls) == 2


async def test_failure_keeps_route_and_applies_backoff():
    nav, routing, ident, token = await setup()
    routing.fail = True
    for second, sequence in ((0, 1), (6, 2), (12, 3)):
        result = await nav.location(ident, None, token, observation(second, sequence))
    assert result["route_revision"] == 1
    assert result["rerouting_status"] == "failed:FORECAST_UNAVAILABLE"
    await nav.location(ident, None, token, observation(18, 4))
    assert len(routing.calls) == 2


async def test_concurrent_duplicate_location_cannot_double_reroute():
    nav, routing, ident, token = await setup()
    await nav.location(ident, None, token, observation(0, 1))
    await nav.location(ident, None, token, observation(6, 2))
    results = await asyncio.gather(
        *(nav.location(ident, None, token, observation(12, 3)) for _ in range(2)),
        return_exceptions=True,
    )
    assert len(routing.calls) == 2
    assert nav.state(ident, None, token)["route_revision"] == 2
    assert any(isinstance(result, dict) for result in results)


async def test_pause_resume_and_stale_update():
    nav, routing, ident, token = await setup()
    await nav.transition(ident, None, token, "PAUSED")
    with pytest.raises(AppError):
        await nav.location(ident, None, token, observation(0, 1))
    await nav.transition(ident, None, token, "ACTIVE")
    await nav.location(ident, None, token, observation(6, 2))
    with pytest.raises(AppError):
        await nav.location(ident, None, token, observation(0, 1))
    assert len(routing.calls) == 1
