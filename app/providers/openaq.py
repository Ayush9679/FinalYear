from datetime import UTC, datetime, timedelta

from app.providers.environment_http import EnvironmentalHTTP, ProviderError
from app.providers.open_meteo import numeric
from app.schemas.environment import (
    License,
    Observation,
    Point,
    Provenance,
    Sensor,
    Station,
    StationPage,
    StationReadings,
    parse_time,
)


def stamp(raw: dict | None) -> datetime | None:
    if raw is None:
        return None
    return parse_time(raw["utc"])


def sensor(raw: dict) -> Sensor:
    return Sensor(
        id=raw["id"],
        parameter=raw["parameter"]["name"],
        unit=raw["parameter"]["units"].replace("μ", "µ"),
    )


def point(raw: dict | None) -> Point | None:
    return Point.model_validate(raw) if raw is not None else None


def station(raw: dict) -> Station:
    licenses = []
    for item in raw.get("licenses") or []:
        attribution = item.get("attribution") or {}
        licenses.append(
            License(
                name=item["name"],
                attribution=attribution.get("name"),
                url=attribution.get("url"),
                date_from=item.get("dateFrom"),
                date_to=item.get("dateTo"),
            )
        )
    return Station(
        id=raw["id"],
        name=raw["name"],
        coordinates=point(raw.get("coordinates")),
        is_mobile=raw.get("isMobile"),
        is_monitor=raw.get("isMonitor"),
        distance_m=numeric(raw.get("distance")),
        provider=(raw.get("provider") or {}).get("name"),
        first_observation=stamp(raw.get("datetimeFirst")),
        last_observation=stamp(raw.get("datetimeLast")),
        sensors=[sensor(item) for item in raw.get("sensors") or []],
        licenses=licenses,
    )


def observation(
    raw: dict, sensor_id: int, info: Sensor | None, station_info: Station, *, latest: bool
) -> Observation:
    end = stamp(raw["datetime"] if latest else raw["period"]["datetimeTo"])
    start = None if latest else stamp(raw["period"]["datetimeFrom"])
    if end is None or (start is not None and start > end):
        raise ValueError("Invalid observation time")
    value = numeric(raw.get("value"))
    flags = []
    if value is None:
        flags.append("missing_values" if raw.get("value") is None else "invalid_value")
    if info is None:
        flags.append("sensor_metadata_unavailable")
    if raw.get("flagInfo", {}).get("hasFlags"):
        flags.append("provider_flagged")
    coordinates = point(raw.get("coordinates"))
    if coordinates is None and station_info.is_mobile is False:
        coordinates = station_info.coordinates
        flags.append("station_coordinates")
    return Observation(
        sensor_id=sensor_id,
        parameter=info.parameter if info else None,
        unit=info.unit if info else None,
        value=value,
        valid_at=end,
        observed_at=end,
        period_start=start,
        interval_seconds=int((end - start).total_seconds()) if start is not None else None,
        coordinates=coordinates,
        quality_flags=flags,
    )


class OpenAQ:
    def __init__(self, transport: EnvironmentalHTTP) -> None:
        self.transport = transport

    async def _page(
        self, path: str, page: int, limit: int, **params
    ) -> tuple[list[dict], int | None]:
        if not 1 <= page <= 20 or not 1 <= limit <= 100:
            raise ValueError("Unsupported pagination")
        raw = await self.transport.openaq(path, params | {"page": page, "limit": limit})
        if not isinstance(raw, dict) or not isinstance(raw.get("results"), list):
            raise ProviderError("INVALID_PROVIDER_RESPONSE", transient=True)
        results = raw["results"]
        if len(results) > limit or any(not isinstance(row, dict) for row in results):
            raise ProviderError("INVALID_PROVIDER_RESPONSE", transient=True)
        meta = raw.get("meta")
        found = meta.get("found") if isinstance(meta, dict) else None
        return results, found if type(found) is int and found >= 0 else None

    async def stations(self, requested: Point, radius: int, page: int, limit: int) -> StationPage:
        if not 1 <= radius <= 25000:
            raise ValueError("Unsupported search radius")
        rows, found = await self._page(
            "locations",
            page,
            limit,
            coordinates=f"{requested.latitude},{requested.longitude}",
            radius=radius,
        )
        try:
            return StationPage(
                requested=requested,
                page=page,
                limit=limit,
                found=found,
                results=[station(row) for row in rows],
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ProviderError("INVALID_PROVIDER_RESPONSE", transient=True) from None

    async def station(self, station_id: int) -> Station:
        if type(station_id) is not int or station_id <= 0:
            raise ValueError("Invalid station ID")
        rows, _ = await self._page(f"locations/{station_id}", 1, 1)
        if not rows:
            raise ProviderError("UPSTREAM_NOT_FOUND")
        try:
            result = station(rows[0])
            if result.id != station_id:
                raise ValueError("Unexpected station")
            return result
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ProviderError("INVALID_PROVIDER_RESPONSE", transient=True) from None

    async def latest(self, site: Station, page: int, limit: int) -> StationReadings:
        rows, found = await self._page(f"locations/{site.id}/latest", page, limit)
        sensors = {item.id: item for item in site.sensors}
        try:
            if any(row["locationsId"] != site.id for row in rows):
                raise ValueError("Unexpected station")
            return self._readings(
                site,
                page,
                limit,
                found,
                "station_latest",
                [
                    observation(
                        row, row["sensorsId"], sensors.get(row["sensorsId"]), site, latest=True
                    )
                    for row in rows
                ],
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ProviderError("INVALID_PROVIDER_RESPONSE", transient=True) from None

    async def history(
        self,
        site: Station,
        sensor_id: int,
        start: datetime,
        end: datetime,
        page: int,
        limit: int,
        *,
        hourly: bool,
    ) -> StationReadings:
        info = next((item for item in site.sensors if item.id == sensor_id), None)
        if (
            info is None
            or start.utcoffset() is None
            or end.utcoffset() is None
            or not timedelta() < end - start <= timedelta(days=14)
            or end > datetime.now(UTC)
        ):
            raise ValueError("Invalid sensor or measurement window")
        endpoint = "hours" if hourly else "measurements"
        rows, found = await self._page(
            f"sensors/{sensor_id}/{endpoint}",
            page,
            limit,
            datetime_from=start.isoformat(),
            datetime_to=end.isoformat(),
        )
        try:
            readings = []
            for row in rows:
                upstream = (
                    sensor({"id": sensor_id, "parameter": row["parameter"]})
                    if row.get("parameter")
                    else info
                )
                reading = observation(row, sensor_id, upstream, site, latest=False)
                if hourly:
                    reading.quality_flags.append("hourly_aggregate")
                    reading.observed_at = None
                readings.append(reading)
            return self._readings(site, page, limit, found, f"sensor_{endpoint}", readings)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ProviderError("INVALID_PROVIDER_RESPONSE", transient=True) from None

    @staticmethod
    def _readings(
        site: Station,
        page: int,
        limit: int,
        found: int | None,
        product: str,
        readings: list[Observation],
    ) -> StationReadings:
        return StationReadings(
            station=site,
            page=page,
            limit=limit,
            found=found,
            results=readings,
            source=Provenance(
                provider="openaq",
                product=product,
                classification="OBSERVED",
                attribution="OpenAQ and the original station data provider",
                retrieved_at=datetime.now(UTC),
                quality_flags=[] if readings else ["no_observations"],
            ),
        )
