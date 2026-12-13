import asyncio
import json
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from secrets import token_hex
from time import monotonic, time

import httpx
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.exceptions import AppError
from app.providers.environment_http import EnvironmentalHTTP, ProviderError
from app.providers.open_meteo import OpenMeteo
from app.providers.openaq import OpenAQ
from app.schemas.environment import Cached, Combined, Component, Point, ProviderStatus, Series


@dataclass
class CacheEntry:
    data: object
    saved: float
    retry_at: float = 0


class EnvironmentCache:
    def __init__(self, capacity: int, stale_limit: int) -> None:
        self.capacity = capacity
        self.stale_limit = stale_limit
        self.entries: OrderedDict[Hashable, CacheEntry] = OrderedDict()
        self.pending: dict[Hashable, asyncio.Task] = {}

    def remember(self, key: Hashable, data: object) -> None:
        self.entries[key] = CacheEntry(data, monotonic())
        self.entries.move_to_end(key)
        while len(self.entries) > self.capacity:
            self.entries.popitem(last=False)

    async def get[T](self, key: Hashable, ttl: int, load: Callable[[], Awaitable[T]]) -> Cached[T]:
        entry = self.entries.get(key)
        now = monotonic()
        age = now - entry.saved if entry else 0
        if entry and age >= ttl + self.stale_limit:
            del self.entries[key]
            entry = None
        if entry is not None:
            self.entries.move_to_end(key)
            if age < ttl:
                return Cached(
                    freshness="fresh", cache="hit", cache_age_seconds=int(age), data=entry.data
                )
            if now < entry.retry_at:
                return Cached(
                    freshness="stale", cache="stale", cache_age_seconds=int(age), data=entry.data
                )

        task = self.pending.get(key)
        if task is None:
            if len(self.pending) >= 32:
                raise ProviderError("PROVIDER_BUSY", transient=True)
            task = asyncio.create_task(self._load(key, load))
            self.pending[key] = task
            task.add_done_callback(self._consume_error)
        try:
            data = await asyncio.shield(task)
            return Cached(freshness="fresh", cache="miss", cache_age_seconds=0, data=data)
        except ProviderError as exc:
            now = monotonic()
            if exc.transient and entry is not None and now - entry.saved < ttl + self.stale_limit:
                entry.retry_at = now + 10
                return Cached(
                    freshness="stale",
                    cache="stale",
                    cache_age_seconds=int(now - entry.saved),
                    data=entry.data,
                )
            raise

    async def _load[T](self, key: Hashable, load: Callable[[], Awaitable[T]]) -> T:
        try:
            data = await load()
            self.entries[key] = CacheEntry(data, monotonic())
            self.entries.move_to_end(key)
            while len(self.entries) > self.capacity:
                self.entries.popitem(last=False)
            return data
        finally:
            self.pending.pop(key, None)

    @staticmethod
    def _consume_error(task: asyncio.Task) -> None:
        if not task.cancelled():
            task.exception()

    async def close(self) -> None:
        tasks = tuple(self.pending.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.entries.clear()


class Environment:
    _TOUCH_CACHE_SCRIPT = """
local score = ARGV[1]
local capacity = tonumber(ARGV[2])
local ttl = tonumber(ARGV[3])
redis.call('ZADD', KEYS[1], score, KEYS[2])
redis.call('EXPIRE', KEYS[1], ttl)
local excess = redis.call('ZCARD', KEYS[1]) - capacity
if excess > 0 then
  local evicted = redis.call('ZRANGE', KEYS[1], 0, excess - 1)
  for _, key in ipairs(evicted) do redis.call('DEL', key); redis.call('ZREM', KEYS[1], key) end
end
return 1
"""

    def __init__(
        self, client: httpx.AsyncClient, settings: Settings, redis: Redis | None = None
    ) -> None:
        self.settings = settings
        self.redis = redis
        transport = EnvironmentalHTTP(client, settings)
        self.meteo = OpenMeteo(transport)
        self.aq = OpenAQ(transport)
        self.cache = EnvironmentCache(
            settings.ENVIRONMENT_CACHE_SIZE, settings.ENVIRONMENT_MAX_STALE_SECONDS
        )

    def status(self) -> ProviderStatus:
        key = self.settings.OPENAQ_API_KEY
        return ProviderStatus(
            open_meteo="configured" if self.settings.OPEN_METEO_ENABLED else "disabled",
            openaq=("configured" if self.settings.OPENAQ_ENABLED else "disabled")
            if key and key.get_secret_value()
            else "not_configured",
        )

    async def series(
        self,
        product: str,
        point: Point,
        *,
        current: bool,
        hours: int,
        variables: tuple[str, ...] | None = None,
    ) -> Cached[Series]:
        ttl = self.settings.AIR_QUALITY_CACHE_TTL_SECONDS
        if product == "weather":
            ttl = (
                self.settings.WEATHER_CACHE_TTL_SECONDS
                if current
                else self.settings.WEATHER_FORECAST_CACHE_TTL_SECONDS
            )

        async def load() -> Series:
            (result,) = await self.meteo.series(
                product, [point], current=current, hours=hours, variables=variables
            )
            if "no_numeric_data" in result.source.quality_flags:
                raise ProviderError("NO_PROVIDER_DATA", transient=True)
            return result

        key = (product, point.latitude, point.longitude, current, hours, variables)
        cached = await self._shared_series(key, ttl, load)
        if current:
            age = (datetime.now(UTC) - cached.data.valid_times[-1]).total_seconds()
            return cached.model_copy(update={"data_age_seconds": max(0, int(age))})
        return cached

    async def _shared_series(self, key, ttl: int, load) -> Cached[Series]:
        """Shared versioned JSON cache with bounded Redis deduplication and local fallback."""
        if self.redis is None:
            return await self.cache.get(key, ttl, load)
        digest = sha256(
            json.dumps(["open_meteo", 1, *key], separators=(",", ":")).encode()
        ).hexdigest()
        cache_key = f"econav:environment:v1:{digest}"
        index_key = "econav:environment:v1:index"
        lock_key = f"{cache_key}:lock"
        stale: tuple[Series, int] | None = None
        try:
            raw = await self.redis.get(cache_key)
            if raw:
                record = json.loads(raw)
                if record.get("version") != 1:
                    raise ValueError("unsupported cache version")
                saved = datetime.fromisoformat(record["stored_at"])
                age = max(0, int((datetime.now(UTC) - saved).total_seconds()))
                if age <= ttl + self.settings.ENVIRONMENT_MAX_STALE_SECONDS:
                    data = Series.model_validate(record["data"])
                    try:
                        await self._touch_shared_cache(index_key, cache_key, ttl)
                    except RedisError:
                        pass
                    if age < ttl:
                        return Cached(
                            freshness="fresh", cache="hit", cache_age_seconds=age, data=data
                        )
                    stale = (data, age)
            lease = token_hex(16)
            acquired = await self.redis.set(
                lock_key,
                lease,
                nx=True,
                ex=max(15, int(self.settings.ENVIRONMENT_REQUEST_TIMEOUT_SECONDS + 5)),
            )
            if not acquired:
                for _ in range(8):
                    await asyncio.sleep(0.1)
                    raw = await self.redis.get(cache_key)
                    if raw:
                        record = json.loads(raw)
                        saved = datetime.fromisoformat(record["stored_at"])
                        age = max(0, int((datetime.now(UTC) - saved).total_seconds()))
                        if (
                            record.get("version") == 1
                            and age < ttl + self.settings.ENVIRONMENT_MAX_STALE_SECONDS
                        ):
                            data = Series.model_validate(record["data"])
                            return Cached(
                                freshness="stale" if age >= ttl else "fresh",
                                cache="stale" if age >= ttl else "hit",
                                cache_age_seconds=age,
                                data=data,
                            )
                raise ProviderError("PROVIDER_BUSY", transient=True)
            try:
                data = await load()
                record = {
                    "version": 1,
                    "stored_at": datetime.now(UTC).isoformat(),
                    "data": data.model_dump(mode="json"),
                }
                try:
                    await self.redis.set(
                        cache_key,
                        json.dumps(record, separators=(",", ":")),
                        ex=max(1, ttl + self.settings.ENVIRONMENT_MAX_STALE_SECONDS),
                    )
                    await self._touch_shared_cache(index_key, cache_key, ttl)
                except RedisError:
                    self.cache.remember(key, data)
                return Cached(freshness="fresh", cache="miss", cache_age_seconds=0, data=data)
            except ProviderError as exc:
                if exc.transient and stale is not None:
                    data, age = stale
                    return Cached(
                        freshness="stale", cache="stale", cache_age_seconds=age, data=data
                    )
                raise
            finally:
                try:
                    await self.redis.eval(
                        "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end",
                        1,
                        lock_key,
                        lease,
                    )
                except RedisError:
                    pass
        except (RedisError, ValueError, KeyError, TypeError):
            # Redis is an optimization for immutable provider data. Keep the bounded
            # per-worker cache and its existing stale-on-transient policy as fallback.
            return await self.cache.get(key, ttl, load)

    async def _touch_shared_cache(self, index_key: str, cache_key: str, ttl: int) -> None:
        await self.redis.eval(
            self._TOUCH_CACHE_SCRIPT,
            1,
            index_key,
            cache_key,
            int(time()),
            self.settings.ENVIRONMENT_REDIS_CACHE_CAPACITY,
            max(1, ttl + self.settings.ENVIRONMENT_MAX_STALE_SECONDS),
        )

    async def combined(self, point: Point, *, current: bool, hours: int) -> Combined:
        async def component(product: str) -> Component:
            try:
                result = await self.series(product, point, current=current, hours=hours)
            except ProviderError as exc:
                return Component(
                    status="disabled" if exc.code == "PROVIDER_DISABLED" else "unavailable"
                )
            return Component(
                status="stale" if result.freshness == "stale" else "available", data=result
            )

        weather, quality = await asyncio.gather(component("weather"), component("air_quality"))
        if weather.data is None and quality.data is None:
            raise AppError(
                503, "ENVIRONMENT_UNAVAILABLE", "Environmental data is temporarily unavailable."
            )
        return Combined(
            status="available" if weather.status == quality.status == "available" else "degraded",
            weather=weather,
            air_quality=quality,
            openaq=self.status().openaq,
        )

    async def stations(self, point: Point, radius: int, page: int, limit: int):
        return await self.cache.get(
            ("stations", point.latitude, point.longitude, radius, page, limit),
            self.settings.STATION_CACHE_TTL_SECONDS,
            lambda: self.aq.stations(point, radius, page, limit),
        )

    async def station(self, station_id: int):
        return await self.cache.get(
            ("station", station_id),
            self.settings.STATION_CACHE_TTL_SECONDS,
            lambda: self.aq.station(station_id),
        )

    async def latest(self, station_id: int, page: int, limit: int):
        async def load():
            site = await self.station(station_id)
            return await self.aq.latest(site.data, page, limit)

        cached = await self.cache.get(
            ("latest", station_id, page, limit),
            self.settings.AIR_QUALITY_CACHE_TTL_SECONDS,
            load,
        )
        if cached.data.results:
            last = max(reading.valid_at for reading in cached.data.results)
            age = (datetime.now(UTC) - last).total_seconds()
            return cached.model_copy(update={"data_age_seconds": max(0, int(age))})
        return cached


def public_provider_error(error: ProviderError) -> AppError:
    if error.code == "UPSTREAM_NOT_FOUND":
        return AppError(404, "STATION_NOT_FOUND", "Monitoring station not found.")
    return AppError(503, error.code, "The requested environmental provider is unavailable.")
