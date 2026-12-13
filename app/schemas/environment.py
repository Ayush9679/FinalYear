from datetime import UTC, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, FiniteFloat

Classification = Literal["OBSERVED", "FORECAST", "REANALYSIS", "MODEL_ESTIMATE"]


class Point(BaseModel):
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)


class Provenance(BaseModel):
    provider: Literal["open_meteo", "openaq"]
    product: str
    classification: Classification
    attribution: str
    source_model: str | None = None
    model_selection: str | None = None
    spatial_resolution_m: int | None = None
    native_interval_seconds: int | None = None
    retrieved_at: AwareDatetime
    initialized_at: AwareDatetime | None = None
    quality_flags: list[str] = Field(default_factory=list)


class Column(BaseModel):
    unit: str
    upstream_unit: str | None
    aqi_standard: Literal["EU", "US"] | None = None
    values: list[FiniteFloat | None]
    quality_flags: list[str] = Field(default_factory=list)


class Series(BaseModel):
    source: Provenance
    requested: Point
    source_point: Point | None
    temporal_resolution_seconds: int
    valid_times: list[AwareDatetime]
    lead_seconds: list[int] | None = None
    parameters: dict[str, Column]


class Sensor(BaseModel):
    id: int
    parameter: str
    unit: str


class License(BaseModel):
    name: str
    attribution: str | None = None
    url: str | None = None
    date_from: str | None = None
    date_to: str | None = None


class Station(BaseModel):
    id: int
    name: str
    coordinates: Point | None
    is_mobile: bool | None = None
    is_monitor: bool | None = None
    distance_m: FiniteFloat | None = None
    provider: str | None = None
    first_observation: AwareDatetime | None = None
    last_observation: AwareDatetime | None = None
    sensors: list[Sensor]
    licenses: list[License]


class Page[T](BaseModel):
    page: int
    limit: int
    found: int | None = None
    results: list[T]


class StationPage(Page[Station]):
    requested: Point


class Observation(BaseModel):
    sensor_id: int
    parameter: str | None
    value: FiniteFloat | None
    unit: str | None
    valid_at: AwareDatetime
    observed_at: AwareDatetime | None = None
    period_start: AwareDatetime | None = None
    interval_seconds: int | None = None
    coordinates: Point | None = None
    quality_flags: list[str] = Field(default_factory=list)


class StationReadings(Page[Observation]):
    station: Station | None = None
    source: Provenance


class Cached[T](BaseModel):
    freshness: Literal["fresh", "stale"]
    cache: Literal["miss", "hit", "stale"]
    cache_age_seconds: int
    data_age_seconds: int | None = None
    data: T


class Component(BaseModel):
    status: Literal["available", "stale", "unavailable", "disabled"]
    data: Cached[Series] | None = None


class ProviderStatus(BaseModel):
    open_meteo: Literal["configured", "disabled"]
    openaq: Literal["configured", "disabled", "not_configured"]


class Combined(BaseModel):
    status: Literal["available", "degraded"]
    weather: Component
    air_quality: Component
    openaq: Literal["configured", "disabled", "not_configured"]


def parse_time(raw: str, *, known_utc: bool = False) -> datetime:
    if not isinstance(raw, str) or "T" not in raw:
        raise ValueError("Expected datetime")
    value = datetime.fromisoformat(raw)
    if value.tzinfo is None:
        if not known_utc:
            raise ValueError("Missing UTC offset")
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
