"""Exercise a synthetic shared navigation session through both local HTTP workers."""

import asyncio
import json
import secrets
from uuid import UUID

import httpx
from redis.asyncio import Redis

from app.core.config import Settings
from app.schemas.environment import Point
from app.schemas.navigation import Start
from app.services.navigation import Navigation


class SyntheticRouting:
    async def pura(self, _request, _saved):
        return {
            "route": {
                "geometry": {"type": "LineString", "coordinates": [[77.59, 12.97], [77.60, 12.98]]},
                "distance_m": 1500.0,
                "uncertainty": {"classification": "synthetic_http_test"},
                "traversals": [],
            }
        }


async def main():
    settings = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://econav:unused@protected-placeholder.invalid/econav?sslmode=verify-full",
        MIGRATION_DATABASE_URL="postgresql://econav:local-only-phase11@postgis:5432/econav?sslmode=disable",
        JWT_SECRET_KEY=secrets.token_hex(32),
    )
    redis = Redis.from_url("redis://127.0.0.1:6379/0", decode_responses=False)
    worker_a = Navigation(SyntheticRouting(), settings, redis=redis)
    journey = Start(
        origin=Point(latitude=12.97, longitude=77.59),
        destination=Point(latitude=12.98, longitude=77.60),
        study_area="synthetic-http-test",
    )
    created = await worker_a.start(journey)
    ident, token = UUID(created["session_id"]), created["session_access_token"]
    headers = {"X-Navigation-Token": token}
    results = {}
    try:
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            fetched = await client.get(
                f"http://127.0.0.1:8001/api/v1/navigation/sessions/{ident}", headers=headers
            )
            ended = await client.post(
                f"http://127.0.0.1:8001/api/v1/navigation/sessions/{ident}/end", headers=headers
            )
            confirmed = await client.get(
                f"http://127.0.0.1:8000/api/v1/navigation/sessions/{ident}", headers=headers
            )
        results = {
            "created_in_separate_worker": True,
            "worker_b_fetch_status": fetched.status_code,
            "worker_b_transition_status": ended.status_code,
            "worker_a_fetch_status": confirmed.status_code,
            "final_status": confirmed.json().get("status"),
            "state_revision": confirmed.json().get("state_revision"),
        }
        if (fetched.status_code, ended.status_code, confirmed.status_code) != (200, 200, 200):
            raise RuntimeError("Cross-worker navigation HTTP request failed.")
        if results["final_status"] != "CANCELLED" or results["state_revision"] != 2:
            raise RuntimeError("Cross-worker state revision did not persist correctly.")
        print(json.dumps(results, indent=2, sort_keys=True))
    finally:
        await redis.delete(worker_a._session_key(ident))
        await redis.zrem(worker_a._active_key(), str(ident))
        await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main())
