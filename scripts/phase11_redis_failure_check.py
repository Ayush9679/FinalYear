"""Verify readiness and request limiting fail closed during local Redis outage."""

import asyncio
import json

import httpx
from redis.asyncio import Redis


async def main():
    redis = Redis.from_url("redis://127.0.0.1:6379/0", socket_timeout=3)
    await redis.execute_command("CLIENT", "PAUSE", "6000")
    async with httpx.AsyncClient(timeout=8) as client:
        readiness = await client.get("http://127.0.0.1:8000/ready")
        limited = await client.post("http://127.0.0.1:8000/api/v1/auth/login", json={})
    await asyncio.sleep(6.2)
    async with httpx.AsyncClient(timeout=8) as client:
        recovered = await client.get("http://127.0.0.1:8000/ready")
    await redis.aclose()
    result = {
        "readiness_during_pause": readiness.status_code,
        "rate_limited_endpoint_during_pause": limited.status_code,
        "readiness_after_redis_recovery": recovered.status_code,
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    if (readiness.status_code, limited.status_code, recovered.status_code) != (503, 503, 200):
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
