import asyncio
import json
import logging
from collections import deque
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from random import uniform
from time import monotonic

import httpx

from app.core.config import Settings

URLS = {
    "weather": "https://api.open-meteo.com/v1/forecast",
    "air_quality": "https://air-quality-api.open-meteo.com/v1/air-quality",
    "archive": "https://archive-api.open-meteo.com/v1/archive",
    "historical_forecast": "https://historical-forecast-api.open-meteo.com/v1/forecast",
    "single_run": "https://single-runs-api.open-meteo.com/v1/forecast",
}
OPENAQ = "https://api.openaq.org/v3/"


class ProviderError(Exception):
    def __init__(self, code: str, *, transient: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.transient = transient


def retry_delay(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        if value.isascii() and value.isdecimal():
            return float(value)
        stamp = parsedate_to_datetime(value)
        if stamp.tzinfo is not None:
            return max(0, (stamp - datetime.now(UTC)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        pass
    return None


class Quota:
    def __init__(self, limits: tuple[tuple[int, int], ...]) -> None:
        self.windows = [(seconds, capacity, deque(), 0) for seconds, capacity in limits]
        self.cooldown = 0.0

    def charge(self, weight: int) -> None:
        now = monotonic()
        if now < self.cooldown:
            raise ProviderError("PROVIDER_THROTTLED", transient=True)
        for i, (seconds, capacity, events, used) in enumerate(self.windows):
            while events and events[0][0] <= now - seconds:
                used -= events.popleft()[1]
            self.windows[i] = (seconds, capacity, events, used)
            if used + weight > capacity:
                raise ProviderError("PROVIDER_THROTTLED", transient=True)
        for i, (seconds, capacity, events, used) in enumerate(self.windows):
            events.append((now, weight))
            self.windows[i] = (seconds, capacity, events, used + weight)


class EnvironmentalHTTP:
    def __init__(self, client: httpx.AsyncClient, settings: Settings) -> None:
        self.client = client
        self.settings = settings
        self.slots = asyncio.Semaphore(settings.ENVIRONMENT_MAX_CONCURRENT_REQUESTS)
        self.meteo_quota = Quota(((60, 120), (3600, 2500), (86400, 8000), (2678400, 240000)))
        self.aq_quota = Quota(((60, 45), (3600, 1500)))
        # HTTPX's standard access record includes the entire URL, including location queries.
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)

    async def meteo(self, product: str, params: dict, *, weight: int) -> object:
        if not self.settings.OPEN_METEO_ENABLED:
            raise ProviderError("PROVIDER_DISABLED")
        return await self._get(URLS[product], params, self.meteo_quota, weight)

    async def openaq(self, path: str, params: dict) -> object:
        key = self.settings.OPENAQ_API_KEY
        if not key or not key.get_secret_value():
            raise ProviderError("PROVIDER_NOT_CONFIGURED")
        if not self.settings.OPENAQ_ENABLED:
            raise ProviderError("PROVIDER_DISABLED")
        # All path segments come from adapter literals or validated positive integers.
        return await self._get(
            OPENAQ + path, params, self.aq_quota, 1, {"X-API-Key": key.get_secret_value()}
        )

    async def _get(
        self,
        url: str,
        params: dict,
        quota: Quota,
        weight: int,
        headers: dict | None = None,
    ) -> object:
        deadline = self.settings.ENVIRONMENT_REQUEST_TIMEOUT_SECONDS
        try:
            async with asyncio.timeout(deadline):
                return await self._attempts(url, params, quota, weight, headers, deadline)
        except TimeoutError:
            logging.getLogger(__name__).warning(
                "environment provider timeout host=%s product=%s deadline_seconds=%s",
                httpx.URL(url).host,
                next((name for name, endpoint in URLS.items() if endpoint == url), "unknown"),
                deadline,
            )
            raise ProviderError("PROVIDER_TIMEOUT", transient=True) from None

    async def _attempts(
        self,
        url: str,
        params: dict,
        quota: Quota,
        weight: int,
        headers: dict | None,
        deadline: float,
    ) -> object:
        error = ProviderError("PROVIDER_UNAVAILABLE", transient=True)
        deadline_at = monotonic() + deadline
        for attempt in range(self.settings.ENVIRONMENT_MAX_RETRIES + 1):
            remaining = deadline_at - monotonic()
            if remaining <= 0:
                raise ProviderError("PROVIDER_TIMEOUT", transient=True)
            wait = 0.0
            try:
                async with self.slots:
                    quota.charge(weight)
                    attempt_timeout = min(20.0, remaining)
                    async with self.client.stream(
                        "GET",
                        url,
                        params=params,
                        headers=headers,
                        follow_redirects=False,
                        timeout=httpx.Timeout(
                            attempt_timeout,
                            connect=min(8.0, attempt_timeout),
                        ),
                    ) as response:
                        status = response.status_code
                        wait = retry_delay(response.headers.get("Retry-After")) or 0
                        remaining = response.headers.get("X-RateLimit-Remaining")
                        reset = retry_delay(response.headers.get("X-RateLimit-Reset"))
                        if status == 429 or remaining == "0" or (status == 503 and wait):
                            wait = max(wait, reset or 0, 1)
                            quota.cooldown = max(quota.cooldown, monotonic() + wait)
                        if status == 200:
                            body = bytearray()
                            async for block in response.aiter_bytes():
                                body.extend(block)
                                if len(body) > 4_000_000:
                                    raise ProviderError("INVALID_PROVIDER_RESPONSE", transient=True)
                            try:
                                return json.loads(body)
                            except (ValueError, RecursionError):
                                raise ProviderError(
                                    "INVALID_PROVIDER_RESPONSE", transient=True
                                ) from None
                        if status == 404:
                            raise ProviderError("UPSTREAM_NOT_FOUND")
                        if status == 429:
                            error = ProviderError("PROVIDER_THROTTLED", transient=True)
                        elif status in {408, 425} or status >= 500:
                            error = ProviderError("PROVIDER_UNAVAILABLE", transient=True)
                        else:
                            raise ProviderError("PROVIDER_REJECTED_REQUEST")
                if wait >= max(0, deadline_at - monotonic()):
                    raise error
            except httpx.TimeoutException:
                error = ProviderError("PROVIDER_TIMEOUT", transient=True)
                logging.getLogger(__name__).warning(
                    "environment provider attempt timeout host=%s attempt=%s",
                    httpx.URL(url).host,
                    attempt + 1,
                )
            except httpx.HTTPError:
                error = ProviderError("PROVIDER_UNAVAILABLE", transient=True)
            if attempt < self.settings.ENVIRONMENT_MAX_RETRIES:
                remaining = deadline_at - monotonic()
                if remaining <= 0:
                    break
                await asyncio.sleep(min(
                    remaining,
                    max(wait, 0.15 * 2**attempt) + uniform(0, 0.08),
                ))
        raise error
