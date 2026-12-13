from datetime import UTC, date, datetime
from math import ceil, isfinite

from app.providers.environment_http import EnvironmentalHTTP, ProviderError
from app.schemas.environment import Classification, Column, Point, Provenance, Series, parse_time

WEATHER = {
    "temperature_2m": "°C",
    "relative_humidity_2m": "%",
    "apparent_temperature": "°C",
    "dew_point_2m": "°C",
    "wind_speed_10m": "m/s",
    "wind_direction_10m": "°",
    "wind_gusts_10m": "m/s",
    "cloud_cover": "%",
    "precipitation": "mm",
    "surface_pressure": "hPa",
    "weather_code": "wmo code",
    "is_day": "1",
    "uv_index": "1",
    "shortwave_radiation": "W/m²",
    "direct_radiation": "W/m²",
    "diffuse_radiation": "W/m²",
    "visibility": "m",
}
POLLUTION = dict.fromkeys(
    ("pm2_5", "pm10", "carbon_monoxide", "nitrogen_dioxide", "sulphur_dioxide", "ozone", "dust"),
    "µg/m³",
) | {"european_aqi": "EAQI", "us_aqi": "USAQI", "uv_index": "1"}
ARCHIVE = {name: unit for name, unit in WEATHER.items() if name not in {"uv_index", "visibility"}}
HISTORY_PRODUCTS = ("archive", "historical_forecast", "single_run")


def fields_for(product: str) -> dict[str, str]:
    return {"archive": ARCHIVE, "air_quality": POLLUTION}.get(product, WEATHER)


def numeric(raw: object) -> float | None:
    if type(raw) not in {float, int}:
        return None
    try:
        return float(raw) if isfinite(raw) else None
    except OverflowError:
        return None


def normalize_column(name: str, unit: str, raw_unit: object, numbers: list) -> Column:
    source_unit = raw_unit if isinstance(raw_unit, str) else None
    canonical_source = (source_unit or "").replace("μ", "µ")
    invalid = any(raw is not None and numeric(raw) is None for raw in numbers)
    values = [numeric(raw) for raw in numbers]
    flags = ["invalid_value"] if invalid else []
    if source_unit is not None and canonical_source == "km/h" and unit == "m/s":
        values = [value / 3.6 if value is not None else None for value in values]
        flags.append("unit_converted")
    elif source_unit is None or canonical_source not in ({unit, ""} if unit == "1" else {unit}):
        if any(raw is not None for raw in numbers):
            flags.append("unexpected_unit" if source_unit is not None else "missing_unit")
        values = [None] * len(numbers)
    if any(value is None for value in values):
        flags.append("missing_values")
    return Column(
        unit=unit,
        upstream_unit=source_unit,
        values=values,
        quality_flags=flags,
        aqi_standard={"european_aqi": "EU", "us_aqi": "US"}.get(name),
    )


def normalize(
    raw: dict,
    point: Point,
    product: str,
    current: bool,
    variables: tuple[str, ...],
    retrieved: datetime,
    initialized: datetime | None,
) -> Series:
    block = "current" if current else "hourly"
    data = raw[block]
    units = raw.get(block + "_units") or {}
    if (
        raw.get("utc_offset_seconds", 0) != 0
        or not isinstance(data, dict)
        or not isinstance(units, dict)
    ):
        raise ValueError("Invalid time or units envelope")
    times = [data["time"]] if current else data["time"]
    if not isinstance(times, list) or not 1 <= len(times) <= 336:
        raise ValueError("Invalid timeline")
    valid = [parse_time(item, known_utc=True) for item in times]
    if any(
        (following - preceding).total_seconds() != 3600
        for preceding, following in zip(valid, valid[1:], strict=False)
    ):
        raise ValueError("Misaligned timeline")
    grid = None
    if raw.get("latitude") is not None and raw.get("longitude") is not None:
        grid = Point(latitude=raw["latitude"], longitude=raw["longitude"])
    columns = {}
    for name in variables:
        missing = name not in data
        values = ([data[name]] if current else data[name]) if not missing else [None] * len(valid)
        if not isinstance(values, list) or len(values) != len(valid):
            raise ValueError("Misaligned variable")
        column = normalize_column(name, fields_for(product)[name], units.get(name), values)
        if missing:
            column.quality_flags.append("unsupported_or_omitted")
        columns[name] = column

    flags = []
    classification: Classification = "MODEL_ESTIMATE" if current else "FORECAST"
    attribution = "Open-Meteo"
    selection = "best_match"
    source_model = spatial = native_seconds = None
    if product == "air_quality":
        source_model, spatial, native_seconds = "CAMS Global", 45000, 10800
        attribution += " and Copernicus Atmosphere Monitoring Service (CAMS)"
        selection = "cams_global"
        flags.append("resampled_model_output")
    elif product == "archive":
        classification = "REANALYSIS"
        source_model, spatial, native_seconds = "ERA5", 25000, 3600
        attribution += " and Copernicus Climate Change Service (C3S) / ECMWF"
        selection = "era5"
    elif product == "single_run":
        source_model, spatial, selection = "ECMWF IFS HRES", 9000, "ecmwf_ifs"
        attribution += " and ECMWF"
    else:
        flags.append("exact_model_and_resolution_unknown")
    if product == "historical_forecast":
        flags.append("stitched_forecast_series")
    if classification != "REANALYSIS" and initialized is None:
        flags.append("initialization_unknown")
    for flag in ("missing_values", "unexpected_unit", "invalid_value"):
        if any(flag in column.quality_flags for column in columns.values()):
            flags.append(flag)
    if all(all(value is None for value in column.values) for column in columns.values()):
        flags.append("no_numeric_data")
    interval = data.get("interval", 0) if current else 3600
    if type(interval) is not int or not 1 <= interval <= 86400:
        raise ValueError("Invalid interval")
    leads = [int((stamp - initialized).total_seconds()) for stamp in valid] if initialized else None
    if leads is not None and any(lead < 0 for lead in leads):
        raise ValueError("Valid time precedes run")
    return Series(
        source=Provenance(
            provider="open_meteo",
            product=product,
            classification=classification,
            attribution=attribution,
            model_selection=selection,
            source_model=source_model,
            spatial_resolution_m=spatial,
            native_interval_seconds=native_seconds,
            retrieved_at=retrieved,
            initialized_at=initialized,
            quality_flags=flags,
        ),
        requested=point,
        source_point=grid,
        temporal_resolution_seconds=interval,
        valid_times=valid,
        lead_seconds=leads,
        parameters=columns,
    )


class OpenMeteo:
    def __init__(self, transport: EnvironmentalHTTP) -> None:
        self.transport = transport

    async def series(
        self,
        product: str,
        points: list[Point],
        *,
        current: bool = False,
        hours: int = 24,
        start: date | None = None,
        end: date | None = None,
        variables: tuple[str, ...] | None = None,
        run: datetime | None = None,
    ) -> list[Series]:
        variables = variables or tuple(fields_for(product))
        if not 1 <= len(points) <= 5 or not set(variables) <= fields_for(product).keys():
            raise ValueError("Unsupported coordinate count or environmental variable")
        if not 1 <= hours <= 72:
            raise ValueError("Unsupported horizon")
        params = {
            "latitude": ",".join(str(point.latitude) for point in points),
            "longitude": ",".join(str(point.longitude) for point in points),
            "timezone": "GMT",
            "current" if current else "hourly": ",".join(variables),
        }
        if product == "air_quality":
            params["domains"] = "cams_global"
        else:
            params.update(temperature_unit="celsius", wind_speed_unit="ms", precipitation_unit="mm")
        if product == "archive":
            params["models"] = "era5"
        if product == "single_run":
            if (
                run is None
                or run.utcoffset() is None
                or run.minute
                or run.second
                or run.microsecond
            ):
                raise ValueError("Single run requires an initialization hour")
            run = run.astimezone(UTC)
            params.update(models="ecmwf_ifs", run=run.strftime("%Y-%m-%dT%H:%M"))
        elif product in HISTORY_PRODUCTS:
            today = datetime.now(UTC).date()
            if start is None or end is None or not 0 <= (end - start).days < 14 or end >= today:
                raise ValueError("Specify a past date window of at most 14 days")
            params.update(start_date=start.isoformat(), end_date=end.isoformat())
        elif not current:
            params["forecast_hours"] = str(hours)
        weight = len(points) * ceil(len(variables) / 10)
        raw = await self.transport.meteo(product, params, weight=weight)
        try:
            payloads = raw if isinstance(raw, list) else [raw]
            retrieved = datetime.now(UTC)
            return [
                normalize(payload, point, product, current, variables, retrieved, run)
                for payload, point in zip(payloads, points, strict=True)
            ]
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ProviderError("INVALID_PROVIDER_RESPONSE", transient=True) from None
