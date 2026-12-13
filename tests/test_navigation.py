from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.core.exceptions import AppError
from app.schemas.navigation import Location, Start
from app.services.navigation import Navigation


class Routing:
    async def pura(self, request, saved):
        return {
            "route": {
                "distance_m": 100.0,
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[77.0, 28.0], [77.001, 28.0], [77.001, 28.001]],
                },
                "uncertainty": {"status": "unavailable"},
            }
        }


async def test_guest_navigation_lifecycle_and_location_validation():
    service = Navigation(Routing(), SimpleNamespace())
    state = await service.start(
        Start(
            origin={"latitude": 28, "longitude": 77},
            destination={"latitude": 28.001, "longitude": 77.001},
            study_area="fixture",
        )
    )
    ident, token = state["session_id"], state["session_access_token"]
    with pytest.raises(AppError):
        service.state(ident, None, "wrong")
    update = await service.location(
        ident,
        None,
        token,
        Location(
            latitude=28, longitude=77, observed_at=datetime.now(UTC), accuracy_m=10, sequence=1
        ),
    )
    assert update["latest_match"]["deviation"] == "ON_ROUTE"
    duplicate = await service.location(
        ident,
        None,
        token,
        Location(
            latitude=28,
            longitude=77,
            observed_at=datetime.now(UTC),
            accuracy_m=10,
            sequence=1,
        ),
    )
    assert duplicate["progress_percent"] == update["progress_percent"]
    assert (await service.transition(ident, None, token, "PAUSED"))["status"] == "PAUSED"
    assert (await service.transition(ident, None, token, "ACTIVE"))["status"] == "ACTIVE"
