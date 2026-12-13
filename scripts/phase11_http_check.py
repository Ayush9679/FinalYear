"""Verify local Compose readiness and shared rate limiting across two API workers."""

import asyncio
import json
from collections import Counter

import httpx


async def main():
    roots = ["http://127.0.0.1:8000", "http://127.0.0.1:8001"]
    results = {}
    async with httpx.AsyncClient(timeout=10) as client:
        for root in roots:
            ready = await client.get(root + "/ready")
            status = await client.get(root + "/api/v1/navigation/status")
            results[root.rsplit(":", 1)[-1]] = {
                "readiness": ready.status_code,
                "navigation_storage": status.json().get("storage"),
                "multi_worker_supported": status.json().get("multi_worker_supported"),
            }
            if ready.status_code != 200 or not status.json().get("multi_worker_supported"):
                raise RuntimeError("A local API worker did not report ready/shared navigation.")

        statuses = Counter()
        for index in range(20):
            response = await client.post(roots[index % 2] + "/api/v1/auth/login", json={})
            statuses[response.status_code] += 1
        if statuses[429] != 5 or statuses[422] != 15:
            raise RuntimeError("Shared login limit did not produce the expected 15/5 split.")
        results["shared_login_rate_limit"] = dict(sorted(statuses.items()))

        oversized = await client.post(
            roots[0] + "/api/v1/auth/login",
            content=b"x" * 1_048_577,
            headers={"content-type": "application/json"},
        )
        metrics = await client.get(roots[1] + "/metrics")
        if oversized.status_code != 413 or metrics.status_code != 200:
            raise RuntimeError("Body-size limit or metrics endpoint verification failed.")
        results["oversized_body_status"] = oversized.status_code
        results["metrics_status"] = metrics.status_code
        results["metrics_records_ready_probe"] = 'path="/ready"' in metrics.text

    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())
