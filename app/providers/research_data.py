import csv
import gzip
from datetime import date
from hashlib import sha256
from io import BytesIO, StringIO

import httpx

from app.ai.dataset import UNITS, Observation
from app.providers.environment_http import EnvironmentalHTTP
from app.providers.openaq import OpenAQ
from app.schemas.environment import Point, parse_time

ARCHIVE = "https://openaq-data-archive.s3.amazonaws.com/"
PARAMETERS = {
    "pm2.5": "pm25",
    "pm25": "pm25",
    "pm2_5": "pm25",
    "pm10": "pm10",
    "temperature": "air_temperature",
    "air temperature": "air_temperature",
}


async def bounded_get(client, url, *, limit=2_000_000, params=None):
    output = bytearray()
    async with client.stream(
        "GET", url, params=params, follow_redirects=False, timeout=15
    ) as response:
        response.raise_for_status()
        async for chunk in response.aiter_bytes():
            if len(output) + len(chunk) > limit:
                raise ValueError("Research response exceeds its byte budget.")
            output.extend(chunk)
    return bytes(output)


def canonical_unit(unit: str):
    unit = unit.strip().lower().replace("μ", "µ").replace("³", "3")
    if unit in {"ug/m3", "µg/m3"}:
        return UNITS["pm25"]
    if unit in {"°c", "celsius", "c"}:
        return UNITS["air_temperature"]
    return None


def archive_url(station: int, day: date):
    if not 1 <= station < 2**31 or day >= date.today():
        raise ValueError("Invalid public archive station or day.")
    return ARCHIVE + (
        f"records/csv.gz/locationid={station}/year={day:%Y}/month={day:%m}/location-{station}-{day:%Y%m%d}.csv.gz"
    )


async def archive_day(client: httpx.AsyncClient, station: int, day: date):
    url = archive_url(station, day)
    return parse_archive(await bounded_get(client, url), station, url)


def parse_archive(raw, station, url, *, provider=None, license=None, targets=None):
    with gzip.GzipFile(fileobj=BytesIO(raw)) as compressed:
        decoded = compressed.read(4_000_001)
    if len(decoded) > 4_000_000:
        raise ValueError("Station day exceeds the decompressed byte budget.")
    reader = csv.DictReader(StringIO(decoded.decode("utf-8-sig")))
    required = {"datetime", "lat", "lon", "parameter", "units", "value"}
    headers = set(reader.fieldnames or ())
    if not required <= headers or not headers & {"sensor_id", "sensors_id"}:
        raise ValueError("Unsupported OpenAQ archive schema.")
    result, rejected, raw_rows, target_rows = [], 0, 0, 0
    for row in reader:
        raw_rows += 1
        target = PARAMETERS.get((row.get("parameter") or "").lower())
        unit = canonical_unit(row.get("units") or "")
        if not target or (targets and target not in targets):
            continue
        target_rows += 1
        if unit != UNITS[target] or str(row.get("flag", "")).lower() in {"true", "1", "bad"}:
            rejected += 1
            continue
        try:
            if row.get("location_id") and int(row["location_id"]) != station:
                raise ValueError("Archive location ID mismatch.")
            stamp = parse_time(row["datetime"])
            observation = Observation(
                station=f"openaq:{station}",
                sensor=row.get("sensors_id") or row["sensor_id"],
                point=Point(latitude=row["lat"], longitude=row["lon"]),
                target=target,
                value=float(row["value"]),
                unit=unit,
                observed_at=stamp,
                source="openaq_archive",
                attribution=f"OpenAQ archive / {row.get('provider') or provider or 'original provider unspecified'}",
                license=row.get("license")
                or license
                or "See OpenAQ and underlying provider terms; row license unspecified",
                quality_flags=["archive_quality_metadata_limited"],
                source_url=url,
            )
        except (ValueError, TypeError, KeyError):
            rejected += 1
            continue
        result.append(observation)
    return result, {
        "url": url,
        "raw_bytes": len(raw),
        "sha256": sha256(raw).hexdigest(),
        "raw_rows": raw_rows,
        "target_rows": target_rows,
        "rejected": rejected,
        "measurement_rows": len(result),
    }


async def openaq_history(client, settings, station_id, sensor_id, start, end, pages):
    if not 1 <= pages <= 5 or not 1 <= station_id < 2**31 or not 1 <= sensor_id < 2**31:
        raise ValueError("Station, sensor, or pagination outside the research budget.")
    provider = OpenAQ(EnvironmentalHTTP(client, settings))
    site = await provider.station(station_id)
    if site.coordinates is None or site.is_mobile:
        raise ValueError("Research alignment requires a fixed station coordinate.")
    result = []
    for page in range(1, pages + 1):
        data = await provider.history(site, sensor_id, start, end, page, 100, hourly=True)
        for reading in data.results:
            target = PARAMETERS.get((reading.parameter or "").lower())
            unit = canonical_unit(reading.unit or "")
            if target and reading.value is not None and unit == UNITS[target]:
                result.append(
                    Observation(
                        station=f"openaq:{station_id}",
                        sensor=str(sensor_id),
                        point=site.coordinates,
                        target=target,
                        value=reading.value,
                        unit=unit,
                        observed_at=reading.valid_at,
                        source="openaq",
                        attribution=f"OpenAQ / {site.provider or 'original provider unspecified'}",
                        license="; ".join(item.name for item in site.licenses)
                        or "Provider terms apply",
                        quality_flags=reading.quality_flags,
                        source_url=f"https://api.openaq.org/v3/sensors/{sensor_id}/hours",
                    )
                )
        if len(data.results) < 100:
            break
    return result
