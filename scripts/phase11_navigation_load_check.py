"""Bounded navigation HTTP workload using the local PostGIS graph and mocked forecasts."""

import argparse
import asyncio
import ipaddress
import json
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from redis.asyncio import Redis

from app.schemas.environment import Point
from scripts.phase11_seed_mock_forecast import seed_point

ROOT = Path(__file__).resolve().parents[1]


def loopback_url(value: str) -> str:
    parts = urlsplit(value)
    try:
        allowed = parts.scheme == "http" and ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        allowed = parts.scheme == "http" and parts.hostname == "localhost"
    if not allowed:
        raise ValueError("Only loopback HTTP URLs are allowed.")
    return value.rstrip("/")


async def measure_gets(client, url: str, token: str, concurrency: int, count: int):
    semaphore = asyncio.Semaphore(concurrency)
    latencies: list[float] = []
    statuses: dict[str, int] = {}

    async def hit():
        async with semaphore:
            started = time.perf_counter()
            response = await client.get(url, headers={"X-Navigation-Token": token})
            latencies.append((time.perf_counter() - started) * 1000)
            status = str(response.status_code)
            statuses[status] = statuses.get(status, 0) + 1

    started = time.perf_counter()
    await asyncio.gather(*(hit() for _ in range(count)))
    elapsed = time.perf_counter() - started
    return {
        "requests": count,
        "concurrency": concurrency,
        "statuses": statuses,
        "requests_per_second": round(count / elapsed, 2),
        "mean_ms": round(statistics.mean(latencies), 2),
        "median_ms": round(statistics.median(latencies), 2),
        "max_ms": round(max(latencies), 2),
    }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker-a", default="http://127.0.0.1:8002")
    parser.add_argument("--worker-b", default="http://127.0.0.1:8003")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "data/raw/production-phase11-final/navigation_load.json",
    )
    args = parser.parse_args()
    worker_a, worker_b = loopback_url(args.worker_a), loopback_url(args.worker_b)
    origin = Point(latitude=28.6328, longitude=77.2197)
    destination = Point(latitude=28.6340, longitude=77.2210)
    await seed_point(origin)
    redis = Redis.from_url("redis://127.0.0.1:6379/0", decode_responses=False)
    session_id: UUID | None = None
    token: str | None = None
    result: dict[str, object] = {
        "environment": "loopback_disposable_postgis_and_redis",
        "forecast_fixture": "synthetic_mock_no_public_provider_calls",
    }
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            created = await client.post(
                f"{worker_a}/api/v1/navigation/sessions",
                json={
                    "origin": origin.model_dump(),
                    "destination": destination.model_dump(),
                    "study_area": "connaught-place",
                    "mode": "shortest",
                },
            )
            created.raise_for_status()
            state = created.json()
            session_id = UUID(state["session_id"])
            token = state["session_access_token"]
            guest_headers = {"X-Navigation-Token": token}
            result["creation_http"] = created.status_code
            result["initial_route_revision"] = state["route_revision"]

            geometry = state["route"]["geometry"]["coordinates"]
            mid = geometry[len(geometry) // 2]
            location_time = datetime.now(UTC).isoformat()
            location = await client.post(
                f"{worker_b}/api/v1/navigation/sessions/{session_id}/location",
                headers=guest_headers,
                json={
                    "latitude": mid[1],
                    "longitude": mid[0],
                    "observed_at": location_time,
                    "accuracy_m": 5,
                    "sequence": 1,
                },
            )
            location.raise_for_status()
            location_state = location.json()
            result["gps_update_http"] = location.status_code
            matched = location_state["latest_match"]["matched_coordinate"]
            matched_point = Point(latitude=matched["latitude"], longitude=matched["longitude"])
            await seed_point(matched_point)

            rerouted = await client.post(
                f"{worker_a}/api/v1/navigation/sessions/{session_id}/reroute",
                headers=guest_headers,
            )
            rerouted.raise_for_status()
            result["manual_reroute_http"] = rerouted.status_code
            result["rerouted_route_revision"] = rerouted.json()["route_revision"]

            confirmed = await client.get(
                f"{worker_b}/api/v1/navigation/sessions/{session_id}", headers=guest_headers
            )
            confirmed.raise_for_status()
            result["cross_worker_state_http"] = confirmed.status_code
            result["cross_worker_route_revision"] = confirmed.json()["route_revision"]
            result["session_reads"] = [
                await measure_gets(
                    client,
                    f"{worker_a if index % 2 == 0 else worker_b}/api/v1/navigation/sessions/{session_id}",
                    token,
                    concurrency,
                    count,
                )
                for index, (concurrency, count) in enumerate(((1, 3), (5, 4), (10, 4)))
            ]
            if any(
                item["statuses"] != {"200": item["requests"]} for item in result["session_reads"]
            ):
                raise RuntimeError("Navigation read workload had unexpected HTTP statuses.")
    finally:
        if session_id is not None:
            await redis.delete(f"econav:navigation:session:{session_id}")
            await redis.zrem("econav:navigation:active", str(session_id))
        await redis.aclose()
    result["temporary_session_removed"] = True
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
