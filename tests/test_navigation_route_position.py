"""Segment projection and reliable-context regression fixtures."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.schemas.navigation import Location, Start
from app.services.navigation import Navigation
from app.services.routing.route_position import project_route


def test_project_route_uses_partial_segments_and_rejects_future_loop():
    coords = [[77, 28], [77.001, 28], [77.001, 28.0001], [77, 28.0001]]
    middle = project_route(coords, 77.0005, 28, None, None)
    assert middle[1] > 0 and middle[1] < 0.5
    # The later parallel segment is physically close but beyond this movement budget.
    constrained = project_route(coords, 77.0005, 28.0001, middle[1], 20)
    assert constrained[3]
    assert constrained[1] < 0.5
    assert constrained[0] > 5


class Routing:
    def __init__(self):
        self.contexts = []

    async def pura(self, request, saved):
        return {
            "dataset_id": "fixture",
            "route": {
                "distance_m": 100,
                "geometry": {"type": "LineString", "coordinates": [[77, 28], [77.001, 28]]},
                "uncertainty": {},
            },
        }

    async def match_location(self, study_area, point, context):
        self.contexts.append(context)
        return [
            (
                SimpleNamespace(id=__import__("uuid").UUID(int=4)),
                0.5,
                (point.longitude, point.latitude),
                0.0,
            )
        ]


async def test_poor_observation_does_not_replace_reliable_topology_context():
    routing = Routing()
    nav = Navigation(routing, SimpleNamespace())
    created = await nav.start(
        Start(
            origin={"latitude": 28, "longitude": 77},
            destination={"latitude": 28, "longitude": 77.001},
            study_area="fixture",
        )
    )
    ident, token = created["session_id"], created["session_access_token"]
    now = datetime.now(UTC)

    def observation(seconds, sequence, accuracy, latitude):
        return Location(
            latitude=latitude,
            longitude=77.0005,
            observed_at=now + timedelta(seconds=seconds),
            accuracy_m=accuracy,
            sequence=sequence,
        )

    await nav.location(ident, None, token, observation(0, 1, 5, 28.001))
    await nav.location(ident, None, token, observation(2, 2, 100, 28.01))
    assert (await nav.location(ident, None, token, observation(4, 3, 5, 28.001)))["latest_match"][
        "matching_method"
    ] == "graph_wide"
    assert routing.contexts[-1]["edge_id"] == "00000000-0000-0000-0000-000000000004"
    assert routing.contexts[-1]["elapsed_seconds"] == pytest.approx(4)


async def test_long_gap_reacquires_without_stale_edge_context():
    routing = Routing()
    nav = Navigation(routing, SimpleNamespace())
    created = await nav.start(
        Start(
            origin={"latitude": 28, "longitude": 77},
            destination={"latitude": 28, "longitude": 77.001},
            study_area="fixture",
        )
    )
    ident, token = created["session_id"], created["session_access_token"]
    now = datetime.now(UTC)
    for seconds, sequence in ((0, 1), (45, 2)):
        await nav.location(
            ident,
            None,
            token,
            Location(
                latitude=28.001,
                longitude=77.0005,
                observed_at=now + timedelta(seconds=seconds),
                accuracy_m=5,
                sequence=sequence,
            ),
        )
    assert routing.contexts[-1]["edge_id"] is None
    assert routing.contexts[-1]["coordinate"] is None


async def test_lower_sequence_with_newer_timestamp_is_rejected():
    from app.core.exceptions import AppError

    routing = Routing()
    nav = Navigation(routing, SimpleNamespace())
    created = await nav.start(
        Start(
            origin={"latitude": 28, "longitude": 77},
            destination={"latitude": 28, "longitude": 77.001},
            study_area="fixture",
        )
    )
    ident, token = created["session_id"], created["session_access_token"]
    now = datetime.now(UTC)
    await nav.location(
        ident,
        None,
        token,
        Location(latitude=28, longitude=77, observed_at=now, accuracy_m=5, sequence=2),
    )
    with pytest.raises(AppError) as rejected:
        await nav.location(
            ident,
            None,
            token,
            Location(
                latitude=28,
                longitude=77.0001,
                observed_at=now + timedelta(seconds=1),
                accuracy_m=5,
                sequence=1,
            ),
        )
    assert rejected.value.code == "OUT_OF_ORDER_LOCATION"
