"""Bounded static-route workload against a loopback API and disposable PostGIS."""

import argparse
import asyncio
import ipaddress
import json
import statistics
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx


def main_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8002/api/v1/routes/compare")
    args = parser.parse_args()
    parts = urlsplit(args.url)
    try:
        allowed = parts.scheme == "http" and ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        allowed = parts.scheme == "http" and parts.hostname == "localhost"
    if not allowed:
        parser.error("Only loopback HTTP is allowed.")
    return args


async def run(url: str) -> list[dict[str, object]]:
    payload = {
        "study_area": "connaught-place",
        "origin": {"latitude": 28.6328, "longitude": 77.2197},
        "destination": {"latitude": 28.6335, "longitude": 77.2205},
        "mode": "shortest",
        "alternatives": 0,
    }
    output = []
    async with httpx.AsyncClient(timeout=20) as client:
        for concurrency, count in ((1, 3), (5, 4), (10, 4)):
            semaphore = asyncio.Semaphore(concurrency)
            latencies: list[float] = []
            statuses: dict[str, int] = {}

            async def hit(semaphore=semaphore, latencies=latencies, statuses=statuses):
                async with semaphore:
                    started = time.perf_counter()
                    response = await client.post(url, json=payload)
                    latencies.append((time.perf_counter() - started) * 1000)
                    key = str(response.status_code)
                    statuses[key] = statuses.get(key, 0) + 1

            started = time.perf_counter()
            await asyncio.gather(*(hit() for _ in range(count)))
            elapsed = time.perf_counter() - started
            result = {
                "workload": "static_shortest_route_warm_cache",
                "requests": count,
                "concurrency": concurrency,
                "statuses": statuses,
                "requests_per_second": round(count / elapsed, 2),
                "mean_ms": round(statistics.mean(latencies), 2),
                "median_ms": round(statistics.median(latencies), 2),
                "max_ms": round(max(latencies), 2),
            }
            if count >= 20:
                result["p95_ms"] = round(sorted(latencies)[int(count * 0.95)], 2)
            output.append(result)
    return output


if __name__ == "__main__":
    args = main_args()
    results = asyncio.run(run(args.url))
    output = Path("data/raw/production-phase11-final/route_load.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))
