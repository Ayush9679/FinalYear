"""Deterministic operation reservation and terminal-state concurrency checks."""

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
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0

    async def pura(self, request, saved):
        self.calls += 1
        if self.calls > 2:
            self.started.set()
            await self.release.wait()
        return {
            "route": {
                "distance_m": 100,
                "geometry": {"type": "LineString", "coordinates": [[77, 28], [77.001, 28]]},
                "uncertainty": {},
            }
        }


async def begin(nav):
    created = await nav.start(
        Start(
            origin={"latitude": 28, "longitude": 77},
            destination={"latitude": 28, "longitude": 77.001},
            study_area="fixture",
        )
    )
    return created["session_id"], created["session_access_token"]


async def test_cancel_during_reroute_rejects_delayed_result_and_isolates_other_session():
    routing = Routing()
    nav = Navigation(routing, SimpleNamespace())
    first, first_token = await begin(nav)
    second, second_token = await begin(nav)
    session = nav.sessions[UUID(first)]
    session.latest = {
        "quality": "good",
        "ambiguous": False,
        "matched_coordinate": {"longitude": 77.0005, "latitude": 28},
    }
    running = asyncio.create_task(nav.reroute(first, None, first_token))
    await routing.started.wait()
    with pytest.raises(AppError) as duplicate:
        await nav.reroute(first, None, first_token)
    assert duplicate.value.code == "NAVIGATION_NOT_REROUTABLE"
    other = await nav.location(
        second,
        None,
        second_token,
        Location(
            latitude=28, longitude=77.0002, observed_at=datetime.now(UTC), accuracy_m=5, sequence=1
        ),
    )
    assert other["status"] == "ACTIVE" and other["state_revision"] == 2
    ended = await nav.transition(first, None, first_token, "CANCELLED")
    assert ended["status"] == "CANCELLED"
    routing.release.set()
    with pytest.raises(AppError) as stale:
        await running
    assert stale.value.code == "STALE_REROUTE"
    assert nav.state(first, None, first_token)["route_revision"] == 1
    assert nav.state(first, None, first_token)["status"] == "CANCELLED"


async def test_expired_session_is_removed_and_cannot_be_resurrected():
    routing = Routing()
    nav = Navigation(routing, SimpleNamespace())
    ident, token = await begin(nav)
    nav.sessions[UUID(ident)].created = datetime.now(UTC) - timedelta(hours=5)
    with pytest.raises(AppError) as missing:
        nav.state(ident, None, token)
    assert missing.value.code == "NAVIGATION_SESSION_NOT_FOUND"
    assert UUID(ident) not in nav.sessions
