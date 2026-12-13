import asyncio
import os
from uuid import uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import make_engine
from app.main import create_app
from app.models.auth import User

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.getenv("ECONAV_LIVE_DB_TESTS") != "1", reason="Opt-in development"),
]
HOT = "315205b644ebb598d8eaef75c6789cdad613059be217620d44ad909c0f7d0762"
BASE = "/api/v1/routes"
JOURNEY = {
    "origin": {"latitude": 28.6315, "longitude": 77.2167},
    "destination": {"latitude": 28.6295, "longitude": 77.219},
    "study_area": "connaught-place",
    "snapshot_id": HOT,
    "mode": "heat",
    "include_segments": True,
    "alternatives": 1,
}


async def test_live_route_snap_compare_exposure_and_cache(client_for):
    cfg = get_settings().model_copy(update={"ENVIRONMENT": "testing"})
    cfg.migration_database_url()
    app = create_app(cfg)
    async with client_for(app) as client:
        result = await client.post(BASE + "/compare", json=JOURNEY)
        assert result.status_code == 200, result.json()
        data = result.json()
        assert data["graph_cache"] == "miss"
        assert data["snapshot"]["mode"] == "historical"
        assert data["objectives"]["pollution"] == "required_data_unavailable"
        assert data["origin"]["off_network_distance_m"] <= 100
        reference = data["routes"][0]
        assert reference["distance_m"] > 0 and reference["modeled_pm25_exposure_ug_min_m3"] is None
        segments = reference["segments"]
        assert any(segment["start"] > 0 or segment["end"] < 1 for segment in segments)
        inputs = {key: JOURNEY[key] for key in ("study_area", "snapshot_id")}
        exposure = await client.post(
            BASE + "/exposure",
            json=inputs
            | {
                "edges": [
                    {key: segment[key] for key in ("edge_id", "start", "end")}
                    for segment in segments
                ]
            },
        )
        assert exposure.status_code == 200, exposure.json()
        assert exposure.json()["routes"][0]["distance_m"] == pytest.approx(reference["distance_m"])
        warm = await client.post(BASE + "/optimize", json=JOURNEY | {"mode": "pollution"})
        assert warm.status_code == 200 and warm.json()["graph_cache"] == "hit"
        assert warm.json()["status"] == "degraded"
        assert warm.json()["shortest_route_id"] == warm.json()["recommended_route_id"]
        invalid = await client.post(BASE + "/optimize", json=JOURNEY | {"snapshot_id": "0" * 64})
        assert invalid.status_code == 404
        far = await client.post(
            BASE + "/compare", json=JOURNEY | {"origin": {"latitude": 0, "longitude": 0}}
        )
        assert far.json()["error"]["code"] == "ORIGIN_OUTSIDE_COVERAGE"


async def test_live_saved_preferences_and_concurrent_isolation(client_for):
    cfg = get_settings().model_copy(update={"ENVIRONMENT": "testing"})
    engine = make_engine(cfg, cfg.migration_database_url())
    sessions = async_sessionmaker(engine)
    email = f"econav-route-{uuid4().hex}@example.com"
    try:
        async with client_for(create_app(cfg)) as client:
            registered = await client.post(
                "/api/v1/auth/register",
                json={
                    "email": email,
                    "password": "a route test password with length",
                    "full_name": "Routing test",
                },
            )
            assert registered.status_code == 201
            headers = {"Authorization": "Bearer " + registered.json()["access_token"]}
            path = "/api/v1/users/me/preferences"
            changed = await client.patch(
                path, headers=headers, json={"walking_speed_kmh": 3, "pollution_priority": 0}
            )
            assert changed.status_code == 200
            first, second = await asyncio.gather(
                client.post(
                    BASE + "/optimize", headers=headers, json=JOURNEY | {"mode": "personalized"}
                ),
                client.post(
                    BASE + "/optimize",
                    headers=headers,
                    json=JOURNEY
                    | {
                        "mode": "personalized",
                        "preferences": {"walking_speed_kmh": 6},
                    },
                ),
            )
            assert first.status_code == second.status_code == 200
            assert first.json()["effective_preferences"]["walking_speed_kmh"] == 3
            assert second.json()["effective_preferences"]["walking_speed_kmh"] == 6
            assert first.json()["routes"][0]["estimated_duration_seconds"] == pytest.approx(
                2 * second.json()["routes"][0]["estimated_duration_seconds"]
            )
            assert (await client.get(path, headers=headers)).json()["walking_speed_kmh"] == 3
    finally:
        try:
            async with sessions.begin() as db:
                await db.execute(delete(User).where(User.email == email))
        finally:
            await engine.dispose()
