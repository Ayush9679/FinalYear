"""Bounded local HTTP load probe. Never accepts non-loopback hosts."""

import argparse
import asyncio
import ipaddress
import json
import statistics
import time
from urllib.parse import urlsplit

import httpx


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000/health")
    parser.add_argument("--requests", type=int, default=300)
    parser.add_argument("--concurrency", type=int, default=10)
    args = parser.parse_args()
    parts = urlsplit(args.url)
    try:
        loopback = ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        loopback = parts.hostname == "localhost"
    if parts.scheme != "http" or not loopback:
        parser.error("Only plain HTTP to localhost or a loopback IP is allowed.")
    if not 1 <= args.requests <= 2000 or not 1 <= args.concurrency <= 20:
        parser.error("Use at most 2,000 requests and 20 concurrent workers.")
    return args


async def main():
    args = parse_args()
    semaphore = asyncio.Semaphore(args.concurrency)
    latencies, statuses = [], {}

    async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:

        async def hit():
            async with semaphore:
                started = time.perf_counter()
                try:
                    response = await client.get(args.url)
                    status = str(response.status_code)
                except httpx.HTTPError as exc:
                    status = "transport_error:" + type(exc).__name__
                latencies.append((time.perf_counter() - started) * 1000)
                statuses[status] = statuses.get(status, 0) + 1

        started = time.perf_counter()
        await asyncio.gather(*(hit() for _ in range(args.requests)))
        elapsed = time.perf_counter() - started

    ordered = sorted(latencies)
    result = {
        "url_path": urlsplit(args.url).path,
        "requests": len(ordered),
        "concurrency_limit": args.concurrency,
        "elapsed_seconds": round(elapsed, 3),
        "throughput_per_second": round(len(ordered) / elapsed, 2),
        "latency_ms": {
            "median": round(statistics.median(ordered), 2),
            "p95": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))], 2),
            "max": round(max(ordered), 2),
        },
        "statuses": statuses,
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if set(statuses) == {"200"} else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
