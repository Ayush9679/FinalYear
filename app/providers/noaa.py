"""NOAA NCEI Global Historical Climatology Network-hourly observations."""

import csv
import re
from collections import Counter
from datetime import date
from io import StringIO

from app.ai.dataset import UNITS, Observation
from app.schemas.environment import Point, parse_time

ROOT = "https://www.ncei.noaa.gov/oa/global-historical-climatology-network/hourly/"
STATIONS = ROOT + "doc/ghcnh-station-list.txt"


def inventory(content, bounds):
    west, south, east, north = bounds
    result = {}
    for row in content.decode("utf-8").splitlines():
        try:
            name, lat, lon, *_ = row.split(maxsplit=4)
            point = Point(latitude=lat, longitude=lon)
        except ValueError:
            continue
        if west <= point.longitude <= east and south <= point.latitude <= north:
            result[name] = {"point": point.model_dump(), "name": row[38:69].strip()}
    return result


def annual_url(station, year):
    if not re.fullmatch(r"[A-Z0-9-]{11}", station) or not 1900 <= year <= date.today().year:
        raise ValueError("Invalid GHCNh station or year.")
    return ROOT + f"access/by-year/{year}/psv/GHCNh_{station}_{year}.psv"


def temperatures(content, station, site, year, start, end):
    reader = csv.DictReader(StringIO(content.decode("utf-8-sig")), delimiter="|")
    required = {
        "STATION",
        "DATE",
        "LATITUDE",
        "LONGITUDE",
        "temperature",
        "temperature_Quality_Code",
    }
    if not required <= set(reader.fieldnames or ()):
        raise ValueError("Unsupported GHCNh PSV columns.")
    rows, counts = [], Counter()
    for record in reader:
        counts["file_rows"] += 1
        try:
            stamp = parse_time(record["DATE"], known_utc=True)
            if not start <= stamp.date() <= end:
                continue
            counts["window_rows"] += 1
            raw = record["temperature"].strip()
            quality = record["temperature_Quality_Code"].strip()
            if not raw:
                counts["missing_temperature"] += 1
                continue
            if quality:
                counts["flagged_temperature"] += 1
                continue
            value = float(raw)
            reported = Point(latitude=record["LATITUDE"], longitude=record["LONGITUDE"])
            point = Point.model_validate(site["point"])
            if (
                not -90 <= value <= 65
                or record["STATION"] != station
                or abs(reported.latitude - point.latitude) > 0.02
                or abs(reported.longitude - point.longitude) > 0.02
            ):
                raise ValueError("Invalid observation or station provenance.")
            rows.append(
                Observation(
                    station=f"ghcnh:{station}",
                    sensor=record.get("temperature_Source_Station_ID") or station,
                    point=point,
                    target="air_temperature",
                    value=value,
                    unit=UNITS["air_temperature"],
                    observed_at=stamp,
                    source="noaa_ghcnh",
                    attribution="NOAA NCEI GHCNh v1",
                    license="Public NOAA data; preserve NCEI and source attribution",
                    quality_flags=[],
                    source_url=annual_url(station, year),
                )
            )
        except (ValueError, KeyError, AttributeError, TypeError):
            counts["invalid_temperature"] += 1
    counts["accepted"] = len(rows)
    return rows, dict(counts)
