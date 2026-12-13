"""Bounded, checksum-verified acquisition for public research inputs."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import httpx

from app.ai.registry import read_json, write_json


@dataclass(frozen=True)
class Download:
    url: str
    path: Path
    limit: int

    @property
    def receipt(self):
        return self.path.with_suffix(self.path.suffix + ".receipt.json")


def cached(item):
    if not item.receipt.is_file():
        return None
    receipt = read_json(item.receipt, 16_000)
    if receipt["url"] != item.url:
        raise ValueError("Cache provenance differs from the requested input.")
    if receipt["status"] == "missing":
        return receipt
    if item.path.stat().st_size > item.limit:
        raise ValueError("Cached file exceeds its byte budget.")
    content = item.path.read_bytes()
    if len(content) != receipt["bytes"] or sha256(content).hexdigest() != receipt["sha256"]:
        raise ValueError("Cached input failed its checksum.")
    return receipt


async def acquire(client, plan, *, requests, byte_budget, seconds, workers, retry_missing=False):
    report = {"downloaded": 0, "reused": 0, "missing": 0, "bytes": 0, "requests": 0, "errors": {}}

    async def fetch(item):
        try:
            prior = cached(item)
            if prior and (prior["status"] != "missing" or not retry_missing):
                report["reused"] += 1
                report["missing"] += prior["status"] == "missing"
                return
        except (OSError, ValueError, KeyError):
            report["errors"][item.url] = "invalid_cache"
            return
        for attempt in range(2):
            if report["requests"] >= requests or report["bytes"] >= byte_budget:
                return
            report["requests"] += 1
            try:
                async with client.stream("GET", item.url, follow_redirects=False) as response:
                    receipt = {"url": item.url, "retrieved_at": datetime.now(UTC).isoformat()}
                    if response.status_code == 404:
                        write_json(item.receipt, receipt | {"status": "missing"})
                        report["missing"] += 1
                        return
                    response.raise_for_status()
                    content = bytearray()
                    async for chunk in response.aiter_bytes():
                        report["bytes"] += len(chunk)
                        if len(content) + len(chunk) > item.limit or report["bytes"] > byte_budget:
                            raise ValueError("Download byte budget exceeded.")
                        content.extend(chunk)
                temporary = item.path.with_suffix(f".{uuid4().hex}.tmp")
                item.path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    temporary.write_bytes(content)
                    temporary.replace(item.path)
                finally:
                    temporary.unlink(missing_ok=True)
                write_json(
                    item.receipt,
                    receipt
                    | {
                        "status": "ok",
                        "bytes": len(content),
                        "sha256": sha256(content).hexdigest(),
                    },
                )
                report["downloaded"] += 1
                return
            except (httpx.HTTPError, ValueError) as error:
                status = (
                    error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
                )
                if attempt or status in {400, 401, 403, 429} or isinstance(error, ValueError):
                    report["errors"][item.url] = status or type(error).__name__
                    return
                await asyncio.sleep(1)

    try:
        async with asyncio.timeout(seconds):
            for offset in range(0, len(plan), workers):
                await asyncio.gather(*(fetch(item) for item in plan[offset : offset + workers]))
    except TimeoutError:
        report["deadline_reached"] = True
    # A receipt is written only after a complete object or a confirmed 404.
    report["completed"] = sum(item.receipt.is_file() for item in plan)
    return report
