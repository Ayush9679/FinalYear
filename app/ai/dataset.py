from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from json import dumps
from math import cos, pi, sin
from random import Random
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    FiniteFloat,
    HttpUrl,
    TypeAdapter,
    model_validator,
)

from app.schemas.environment import Point, Series

Target = Literal["air_temperature", "pm25", "pm10", "land_surface_temperature", "heat_index"]
TRAINABLE = ("air_temperature", "pm25", "pm10", "land_surface_temperature")
UNITS = {
    "air_temperature": "°C",
    "pm25": "µg/m³",
    "pm10": "µg/m³",
    "land_surface_temperature": "°C",
    "heat_index": "°C",
}
WEATHER_FIELDS = ("temperature_2m", "relative_humidity_2m", "wind_speed_10m", "surface_pressure")
ONLINE_FEATURES = (
    *WEATHER_FIELDS,
    "lead_hours",
    "hour_sin",
    "hour_cos",
    "year_sin",
    "year_cos",
    "weekday",
)
MAX_ROWS = 200_000
FIXED_LEAD_HOURS = 48
RESEARCH_HORIZON_HOURS = 24
SOURCE_TIMESTAMP = TypeAdapter(AwareDatetime)


def digest(value) -> str:
    return sha256(
        dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def dataset_fingerprint(rows) -> str:
    fingerprint = sha256(b"[")
    for index, row in enumerate(rows):
        if index:
            fingerprint.update(b",")
        fingerprint.update(
            dumps(
                row.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()
        )
    fingerprint.update(b"]")
    return fingerprint.hexdigest()


class Observation(BaseModel):
    station: str = Field(min_length=1, max_length=100)
    sensor: str = Field(min_length=1, max_length=100)
    point: Point
    target: Target
    value: FiniteFloat
    unit: str
    observed_at: AwareDatetime
    source: Literal[
        "openaq",
        "openaq_archive",
        "noaa_ghcnh",
        "station_import",
        "landsat_c2_l2",
        "synthetic_test",
    ]
    attribution: str = Field(min_length=1, max_length=500)
    license: str = Field(min_length=1, max_length=300)
    scene: str | None = None
    quality_flags: list[str] = Field(default_factory=list, max_length=20)
    source_url: str | None = None


class ExtraFeature(BaseModel):
    value: FiniteFloat | None
    available_at: AwareDatetime
    source: str
    group: str | None = None
    provenance: dict = Field(default_factory=dict)


class RunPublication(BaseModel):
    model: str = Field(min_length=1, max_length=120)
    initialized_at: AwareDatetime
    published_at: AwareDatetime
    evidence: HttpUrl

    @model_validator(mode="after")
    def valid_publication(self):
        if self.published_at < self.initialized_at or self.evidence.scheme != "https":
            raise ValueError("Publication must follow initialization and have HTTPS evidence.")
        return self


class Sample(BaseModel):
    observation: Observation
    initialized_at: AwareDatetime | None
    valid_at: AwareDatetime
    feature_available_at: AwareDatetime
    feature_group: str
    features: dict[str, FiniteFloat | None]
    forecast_source: dict
    extra_features: dict[str, ExtraFeature] = Field(default_factory=dict)

    @model_validator(mode="after")
    def causality(self):
        if not self.feature_available_at <= self.valid_at == self.observation.observed_at:
            raise ValueError("Invalid feature or observation timeline.")
        if self.forecast_source.get("classification") != "FORECAST":
            raise ValueError("Predictors require forecast provenance.")
        if any(
            feature.available_at > self.feature_available_at
            for feature in self.extra_features.values()
        ):
            raise ValueError("Auxiliary feature was not available at forecast issuance.")
        if self.forecast_source.get("product") == "previous_runs":
            predictor = SOURCE_TIMESTAMP.validate_python(
                self.forecast_source.get("predictor_valid_at")
            )
            if (
                self.initialized_at is not None
                or self.forecast_source.get("availability_verified") is not False
                or self.forecast_source.get("published_at") is not None
                or self.features.get("lead_hours") != FIXED_LEAD_HOURS
                or self.feature_available_at
                != self.valid_at - timedelta(hours=RESEARCH_HORIZON_HOURS)
                or not timedelta(0) <= self.valid_at - predictor < timedelta(hours=1)
                or predictor.minute != 0
                or predictor.second != 0
                or predictor.microsecond != 0
            ):
                raise ValueError("Invalid fixed-lead timing or publication metadata.")
            return self
        if self.initialized_at is None or self.initialized_at > self.feature_available_at:
            raise ValueError("An individual run requires a known initialization before cutoff.")
        if self.forecast_source.get("availability_verified") is True:
            evidence = RunPublication.model_validate(self.forecast_source.get("publication"))
            if (
                evidence.initialized_at != self.initialized_at
                or evidence.published_at != self.feature_available_at
                or evidence.model != self.forecast_source.get("source_model")
            ):
                raise ValueError("Forecast publication evidence does not match the sample.")
        elif self.feature_available_at != self.initialized_at:
            raise ValueError("Unverified runs use initialization only as an alignment assumption.")
        return self

    @property
    def id(self) -> str:
        return digest(
            [
                self.observation.target,
                self.observation.station,
                self.valid_at.astimezone(UTC).isoformat(),
            ]
        )


def feature_vector(series: Series, index: int, timezone: str = "Asia/Kolkata") -> dict:
    source = series.source
    if (
        source.product != "single_run"
        or source.classification != "FORECAST"
        or source.initialized_at is None
    ):
        raise ValueError("A forecast with a known individual initialization is required.")
    stamp = series.valid_times[index]
    lead = (stamp - source.initialized_at).total_seconds() / 3600
    if not 0 <= lead <= 240:
        raise ValueError("Forecast lead is outside the processing window.")
    return {
        name: series.parameters[name].values[index] if name in series.parameters else None
        for name in WEATHER_FIELDS
    } | calendar_fields(stamp, lead, timezone)


def calendar_fields(stamp, lead, timezone="Asia/Kolkata"):
    local = stamp.astimezone(ZoneInfo(timezone))
    hour = (local.hour + local.minute / 60) * 2 * pi / 24
    year = (local.timetuple().tm_yday - 1) * 2 * pi / 365.25
    return {
        "lead_hours": lead,
        "hour_sin": sin(hour),
        "hour_cos": cos(hour),
        "year_sin": sin(year),
        "year_cos": cos(year),
        "weekday": local.weekday(),
    }


def at_valid_time(series: Series, when: datetime):
    if when in series.valid_times:
        return series, series.valid_times.index(when), [when.isoformat()]
    for i, (left, right) in enumerate(
        zip(series.valid_times, series.valid_times[1:], strict=False)
    ):
        if left < when < right and (right - left).total_seconds() == 3600:
            fraction = (when - left).total_seconds() / 3600
            columns = {}
            for name, column in series.parameters.items():
                a, b = column.values[i : i + 2]
                values = [a + fraction * (b - a)] if a is not None and b is not None else [None]
                columns[name] = column.model_copy(update={"values": values})
            return (
                series.model_copy(
                    update={"valid_times": [when], "parameters": columns, "lead_seconds": None}
                ),
                0,
                [left.isoformat(), right.isoformat()],
            )
    return None


def build(
    observations: list[Observation],
    forecasts: dict[str, list[Series]],
    target: Target,
    extras: dict[str, dict[str, ExtraFeature]] | None = None,
    publications: dict[tuple[str, datetime], RunPublication] | None = None,
) -> tuple[list[Sample], dict]:
    if len(observations) > MAX_ROWS:
        raise ValueError("Dataset exceeds the research row budget.")
    grouped = defaultdict(list)
    counters = Counter()
    for item in observations:
        if item.target != target:
            continue
        if (
            item.unit != UNITS[target]
            or "provider_flagged" in item.quality_flags
            or (target in {"pm25", "pm10"} and item.value < 0)
            or (
                target in {"air_temperature", "land_surface_temperature"}
                and not -90 <= item.value <= 100
            )
        ):
            counters["invalid_or_flagged"] += 1
            continue
        if target == "heat_index" or (
            item.source != "synthetic_test"
            and ((target == "land_surface_temperature") != (item.source == "landsat_c2_l2"))
        ):
            counters["wrong_target_source"] += 1
            continue
        grouped[item.station, item.observed_at].append(item)

    result = []
    for _, group in sorted(grouped.items()):
        if len({(item.value, item.point.latitude, item.point.longitude) for item in group}) != 1:
            counters["conflicting_station_timestamp"] += len(group)
            continue
        counters["duplicates_removed"] += len(group) - 1
        obs = min(group, key=lambda item: (item.sensor, item.source))
        matches = []
        for candidate in forecasts.get(obs.station, []):
            init_time = candidate.source.initialized_at
            if (
                candidate.source.product != "single_run"
                or candidate.source.classification != "FORECAST"
                or init_time is None
                or init_time > obs.observed_at
            ):
                continue
            if (
                abs(candidate.requested.latitude - obs.point.latitude) > 0.001
                or abs(candidate.requested.longitude - obs.point.longitude) > 0.001
            ):
                continue
            publication = (publications or {}).get((candidate.source.source_model, init_time))
            if publication and publication.published_at > obs.observed_at:
                continue
            aligned = at_valid_time(candidate, obs.observed_at)
            if aligned is not None:
                matches.append((*aligned, publication))
        if not matches:
            counters["no_aligned_issued_forecast"] += 1
            continue
        series, idx, source_times, publication = max(
            matches, key=lambda value: (value[3] is not None, value[0].source.initialized_at)
        )
        init = series.source.initialized_at
        available = publication.published_at if publication else init
        extra = {
            name: feature
            for name, feature in (extras or {}).get(obs.station, {}).items()
            if feature.available_at <= available and name not in ONLINE_FEATURES
        }
        group_id = digest([series.source.source_model, init.astimezone(UTC).isoformat()])
        row = Sample(
            observation=obs,
            initialized_at=init,
            valid_at=obs.observed_at,
            feature_available_at=available,
            feature_group=group_id,
            forecast_source=series.source.model_dump(mode="json")
            | {
                "grid_point": series.source_point.model_dump() if series.source_point else None,
                "lead_seconds": (obs.observed_at - init).total_seconds(),
                "source_valid_times": source_times,
                "availability_verified": publication is not None,
                **({"publication": publication.model_dump(mode="json")} if publication else {}),
                "alignment": "exact" if len(source_times) == 1 else "within_issued_run_linear",
            },
            features=feature_vector(series, idx)
            | {name: feature.value for name, feature in extra.items()},
            extra_features=extra,
        )
        result.append(row)
    return sorted(result, key=lambda item: (item.valid_at, item.observation.station)), dict(
        counters
    )


class Gates(BaseModel):
    samples: int = Field(default=500, ge=12, le=MAX_ROWS)
    locations: int = Field(default=5, ge=3, le=100)
    days: int = Field(default=60, ge=8, le=1000)
    months: int = Field(default=3, ge=1, le=12)
    split_rows: int = Field(default=30, ge=3, le=500)
    feature_completeness: float = Field(default=0.8, ge=0.5, le=1)
    calibration_runs: int = Field(default=10, ge=5, le=100)


def readiness(rows: list[Sample], gates: Gates) -> dict:
    stations = {row.observation.station for row in rows}
    days = {row.valid_at.astimezone(UTC).date() for row in rows}
    months = {(day.year, day.month) for day in days}
    names = sorted({name for row in rows for name in row.features})
    completeness = {
        name: sum(row.features.get(name) is not None for row in rows) / len(rows) for name in names
    }
    unique_count = len({row.id for row in rows})
    counts = {
        "samples": unique_count,
        "locations": len(stations),
        "days": len(days),
        "months": len(months),
    }
    blockers = [f"minimum_{name}" for name, count in counts.items() if count < getattr(gates, name)]
    if unique_count != len(rows):
        blockers.append("duplicate_independent_id")
    if (
        len({(row.observation.point.latitude, row.observation.point.longitude) for row in rows})
        < gates.locations
    ):
        blockers.append("minimum_distinct_coordinates")
    if len({row.observation.value for row in rows}) < 5:
        blockers.append("insufficient_target_variation")
    if any(completeness.get(name, 0) < gates.feature_completeness for name in WEATHER_FIELDS):
        blockers.append("insufficient_forecast_features")
    group_count = len({row.feature_group for row in rows})
    fixed_lead = bool(rows) and all(
        row.forecast_source.get("product") == "previous_runs" for row in rows
    )
    return counts | {
        "blockers": blockers,
        "feature_completeness": completeness,
        "independent_sampling_unit": "station-time or raster-cell-time",
        "run_count": None if fixed_lead else group_count,
        **({"proxy_group_count": group_count} if fixed_lead else {}),
        "synthetic": any(row.observation.source == "synthetic_test" for row in rows),
    }


def split(rows: list[Sample], seed: int) -> dict[str, list[Sample]]:
    locations = sorted({row.observation.station for row in rows})
    if len(locations) < 3:
        raise ValueError("Insufficient locations for a spatial holdout.")
    dates = sorted({row.valid_at.astimezone(UTC).date() for row in rows})
    a, b, c, d = (dates[min(len(dates) - 1, int(len(dates) * f))] for f in (0.50, 0.65, 0.80, 0.90))
    spatial_count = max(2 if len(locations) >= 5 else 1, len(locations) // 5)
    candidates = locations
    if all(row.forecast_source.get("product") == "previous_runs" for row in rows):
        observed_days = defaultdict(set)
        for row in rows:
            day = row.valid_at.astimezone(UTC).date()
            if day >= d + timedelta(days=2):
                observed_days[row.observation.station].add(day)
        candidates = sorted(site for site, days in observed_days.items() if len(days) >= 4)
    spatial = set(Random(seed).sample(candidates, min(spatial_count, len(candidates))))
    names = ("train", "validation", "calibration", "temporal_test", "spatial_test")
    result = {name: [] for name in names}
    indexed = []
    last = {}
    for row in rows:
        day = row.valid_at.astimezone(UTC).date()
        held_out = row.observation.station in spatial
        if held_out != (day >= d):
            continue
        phase = 4 if held_out else 0 if day < a else 1 if day < b else 2 if day < c else 3
        groups = [row.feature_group]
        if row.forecast_source.get("product") == "previous_runs" and phase:
            boundary = (a, b, c, d)[phase - 1]
            if day < boundary + timedelta(days=2):
                continue
        if row.observation.scene:
            groups.append("scene:" + row.observation.scene)
        indexed.append((row, phase, groups))
        for group in groups:
            last[group] = max(last.get(group, 0), phase)
    for row, phase, groups in indexed:
        if all(last[group] == phase for group in groups):
            result[names[phase]].append(row)
    return result
