"""Opt-in HTTP ownership verification on the isolated development database."""

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import make_engine
from app.models.auth import User
from scripts.replay_navigation import interpolate

pytestmark = [
    pytest.mark.live,
    pytest.mark.environment_live,
    pytest.mark.skipif(
        os.getenv("ECONAV_LIVE_DB_TESTS") != "1" or os.getenv("ECONAV_LIVE_ENV_TESTS") != "1",
        reason="Opt-in isolated database and live forecast providers",
    ),
]

JOURNEY = {
    "origin": {"latitude": 28.630562956775012, "longitude": 77.21463657986457},
    "destination": {"latitude": 28.631158443656183, "longitude": 77.21588491960937},
    "study_area": "connaught-place",
    "mode": "fastest",
}
NAV_HTTP_RESPONSES = []


@pytest.fixture
async def local_navigation_server():
    settings = get_settings().model_copy(update={"ENVIRONMENT": "testing"})
    settings.migration_database_url()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:create_app",
        "--factory",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--no-access-log",
        "--no-proxy-headers",
        env=os.environ | {"ENVIRONMENT": "testing"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        NAV_HTTP_RESPONSES.clear()

        async def record_response(response):
            NAV_HTTP_RESPONSES.append(
                {
                    "method": response.request.method,
                    "path": re.sub(
                        r"/[0-9a-f]{8}-[0-9a-f-]{27,}(?=/|$)",
                        "/{session_id}",
                        response.request.url.path,
                    ),
                    "status": response.status_code,
                }
            )

        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", timeout=30, trust_env=False
        ) as client:
            client.event_hooks["response"].append(record_response)
            for _ in range(100):
                if process.returncode is not None:
                    pytest.fail("Local navigation Uvicorn failed to start.")
                try:
                    response = await client.get("/health")
                except httpx.ConnectError:
                    await asyncio.sleep(0.1)
                else:
                    assert response.status_code == 200
                    break
            else:
                pytest.fail("Timed out waiting for local navigation Uvicorn.")
            yield client
    finally:
        if process.returncode is None:
            process.terminate()
        await asyncio.wait_for(process.wait(), timeout=10)


async def test_authenticated_and_guest_navigation_http_ownership(local_navigation_server):
    settings = get_settings().model_copy(update={"ENVIRONMENT": "testing"})
    engine = make_engine(settings, settings.migration_database_url())
    sessions = async_sessionmaker(engine)
    emails = [f"econav-nav-{uuid4().hex}@example.com" for _ in range(2)]
    try:
        client = local_navigation_server
        headers = []
        for email in emails:
            created = await client.post(
                "/api/v1/auth/register",
                json={
                    "email": email,
                    "password": "synthetic navigation test password",
                    "full_name": "Navigation test",
                },
            )
            assert created.status_code == 201
            headers.append({"Authorization": "Bearer " + created.json()["access_token"]})
        owned = await client.post("/api/v1/navigation/sessions", headers=headers[0], json=JOURNEY)
        assert owned.status_code == 200, owned.json()
        ident = owned.json()["session_id"]
        path = f"/api/v1/navigation/sessions/{ident}"
        assert "session_access_token" not in owned.json()
        assert (await client.get(path, headers=headers[0])).status_code == 200
        assert (await client.get(path, headers=headers[1])).status_code == 404
        assert (await client.get(path)).status_code == 404
        assert (
            await client.get(path, headers={"Authorization": "Bearer invalid"})
        ).status_code == 401
        assert (await client.get(path + "/instructions", headers=headers[0])).status_code == 200
        owner_update = await client.post(
            path + "/location",
            headers=headers[0],
            json={
                "latitude": JOURNEY["origin"]["latitude"],
                "longitude": JOURNEY["origin"]["longitude"],
                "observed_at": datetime.now(UTC).isoformat(),
                "accuracy_m": 5,
                "sequence": 1,
            },
        )
        assert owner_update.status_code == 200
        assert (await client.post(path + "/reroute", headers=headers[0])).status_code == 200
        assert (await client.post(path + "/pause", headers=headers[1])).status_code == 404
        assert (await client.post(path + "/pause", headers=headers[0])).status_code == 200
        assert (await client.post(path + "/resume", headers=headers[0])).status_code == 200
        assert (await client.post(path + "/end", headers=headers[0])).status_code == 200

        guest = await client.post("/api/v1/navigation/sessions", json=JOURNEY)
        assert guest.status_code == 200, guest.json()
        guest_path = f"/api/v1/navigation/sessions/{guest.json()['session_id']}"
        token = {"X-Navigation-Token": guest.json()["session_access_token"]}
        assert (await client.get(guest_path, headers=token)).status_code == 200
        assert (
            await client.get(guest_path, headers={"X-Navigation-Token": "wrong"})
        ).status_code == 404
        update = await client.post(
            guest_path + "/location",
            headers=token,
            json={
                "latitude": JOURNEY["origin"]["latitude"],
                "longitude": JOURNEY["origin"]["longitude"],
                "observed_at": datetime.now(UTC).isoformat(),
                "accuracy_m": 5,
                "sequence": 1,
            },
        )
        assert update.status_code == 200
        assert update.json()["state_revision"] == 2
        guest_state = await client.get(guest_path, headers=token)
        coords = guest_state.json()["route"]["geometry"]["coordinates"]
        route_points = interpolate(coords, spacing_m=15)
        arrival = guest_state.json()
        observed = datetime.now(UTC) + timedelta(seconds=1)
        for sequence, point in enumerate(route_points[1:], 2):
            arrival_response = await client.post(
                guest_path + "/location",
                headers=token,
                json={
                    "latitude": point[1],
                    "longitude": point[0],
                    "observed_at": (observed + timedelta(seconds=sequence * 5)).isoformat(),
                    "accuracy_m": 5,
                    "sequence": sequence,
                },
            )
            assert arrival_response.status_code == 200
            arrival = arrival_response.json()
        assert arrival["status"] == "ARRIVED"
        evidence = {
            "transport": "HTTP over loopback to a running Uvicorn process",
            "isolated_database": True,
            "responses": NAV_HTTP_RESPONSES,
        }

        def write_evidence():
            artifact_dir = Path("data/raw/navigation-phase9-final-20261126")
            artifact_dir.mkdir(parents=True, exist_ok=True)
            (artifact_dir / "http_live_verification.json").write_text(
                json.dumps(evidence, indent=2)
            )

        await asyncio.to_thread(write_evidence)
    finally:
        try:
            async with sessions.begin() as db:
                await db.execute(delete(User).where(User.email.in_(emails)))
        finally:
            await engine.dispose()
