import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from json import dumps
from math import ceil

from app.providers.environment_http import ProviderError
from app.schemas.environment import Point, Series
from app.services.environment import Environment

URLS = {
    "weather": "https://api.open-meteo.com/v1/forecast",
    "air_quality": "https://air-quality-api.open-meteo.com/v1/air-quality",
    "archive": "https://archive-api.open-meteo.com/v1/archive",
    "historical_forecast": "https://historical-forecast-api.open-meteo.com/v1/forecast",
    "single_run": "https://single-runs-api.open-meteo.com/v1/forecast",
}
SNAPSHOT_WEATHER_VARIABLES = (
    "temperature_2m",
    "relative_humidity_2m",
    "shortwave_radiation",
)


def digest(material: object) -> str:
    return sha256(
        dumps(material, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def select_background(
    series: Series,
    requested: datetime,
    now: datetime,
    age_limit: int,
    *,
    historical: bool = False,
    cache: str = "miss",
    fresh: bool = True,
) -> dict:
    source = series.source.model_dump(mode="json")
    # Provider timestamps identify the start of the native interval.  A 15-minute
    # snapshot at 19:45 therefore uses an hourly value stamped 19:00; it is not a
    # 45-minute temporal gap.  Alignment and freshness are intentionally checked
    # separately: an interval can contain the request while its source is stale.
    interval = series.temporal_resolution_seconds
    containing = [
        i
        for i, valid_time in enumerate(series.valid_times)
        if valid_time <= requested < valid_time + timedelta(seconds=interval)
    ]
    if containing:
        index = containing[0]
    else:
        index = min(
            range(len(series.valid_times)),
            key=lambda i: (abs(series.valid_times[i] - requested), series.valid_times[i]),
        )
    valid = series.valid_times[index]
    offset = int((valid - requested).total_seconds())
    age = max(0, int((now - series.source.retrieved_at).total_seconds()))
    flags = list(series.source.quality_flags)
    status = "available"
    if not containing and abs(offset) > interval / 2:
        status = "unavailable"
        flags.append("temporal_gap")
    elif not historical and (
        not fresh
        or age > age_limit
        or (
            series.source.classification == "MODEL_ESTIMATE"
            and (now - valid).total_seconds() > age_limit
        )
    ):
        status = "stale"
        flags.append("source_stale")
    values = {
        key: {
            "value": col.values[index] if status == "available" else None,
            "unit": col.unit,
            "upstream_unit": col.upstream_unit,
            "aqi_standard": col.aqi_standard,
            "quality_flags": col.quality_flags,
        }
        for key, col in series.parameters.items()
    }
    source.update(quality_flags=flags)
    record = {
        "status": status,
        "source": source,
        "url": URLS[series.source.product],
        "valid_at": valid.isoformat(),
        "temporal_offset_seconds": offset,
        "temporal_resolution_seconds": series.temporal_resolution_seconds,
        "lead_seconds": series.lead_seconds[index] if series.lead_seconds else None,
        "requested_point": series.requested.model_dump(),
        "provider_grid_point": series.source_point.model_dump() if series.source_point else None,
        "parameters": values,
    }
    identity = record | {
        "source": {key: value for key, value in source.items() if key != "retrieved_at"}
    }
    return record | {"fingerprint": digest(identity), "retrieval_age_seconds": age, "cache": cache}


def unavailable(reason: str) -> dict:
    return {
        "status": "unavailable",
        "reason": reason,
        "parameters": {},
        "fingerprint": digest(reason),
    }


async def fetch_background(
    env: Environment,
    point: Point,
    mode: str,
    requested: datetime,
    budget: int,
    *,
    historical_product: str = "archive",
    run: datetime | None = None,
) -> dict:
    now = datetime.now(UTC)
    if requested.utcoffset() is None:
        raise ValueError("Requested time must include a UTC offset.")
    delta = (requested - now).total_seconds()
    if mode == "current" and abs(delta) > 1800:
        raise ValueError("Current requests must be within 30 minutes of now.")
    if mode == "forecast" and not 0 <= delta <= 70 * 3600:
        raise ValueError("Forecast times must be within the next 70 hours.")
    if mode == "historical" and requested.date() >= now.date():
        raise ValueError("Historical date must precede the current UTC date.")
    if (
        mode == "historical"
        and historical_product == "single_run"
        and (run is None or run.utcoffset() is None or run > requested)
    ):
        raise ValueError(
            "An archived run must have a known initialization at or before the requested time."
        )
    products = ("weather", "air_quality") if mode != "historical" else ("weather",)
    if not len(products) <= budget <= 2:
        raise ValueError("The upstream request budget is too small for the requested mode.")

    async def load(product: str):
        try:
            if mode == "historical":
                (series,) = await env.meteo.series(
                    historical_product,
                    [point],
                    start=requested.date(),
                    end=requested.date(),
                    run=run,
                )
                return select_background(
                    series,
                    requested,
                    now,
                    env.settings.RISK_MAX_SNAPSHOT_AGE_SECONDS,
                    historical=True,
                )
            hours = min(72, ceil(max(0, delta) / 3600) + 2) if mode == "forecast" else 1
            cached = await env.series(
                product,
                point,
                current=mode == "current",
                hours=hours,
                variables=SNAPSHOT_WEATHER_VARIABLES if product == "weather" else None,
            )
            return select_background(
                cached.data,
                requested,
                datetime.now(UTC),
                env.settings.RISK_MAX_SNAPSHOT_AGE_SECONDS,
                cache=cached.cache,
                fresh=cached.freshness == "fresh",
            )
        except ProviderError as error:
            return unavailable(error.code)

    sources = dict(
        zip(products, await asyncio.gather(*(load(product) for product in products)), strict=True)
    )
    sources.setdefault("air_quality", unavailable("historical_pollution_not_selected"))
    if all(source["status"] != "available" for source in sources.values()):
        raise ValueError("No temporally valid environmental background was returned.")
    return sources


def value(source: dict, field: str) -> float | None:
    return source.get("parameters", {}).get(field, {}).get("value")
