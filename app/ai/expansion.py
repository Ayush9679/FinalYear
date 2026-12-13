"""Independent observation selection and fixed-lead experiment exports."""

import csv
import gzip
from collections import defaultdict
from datetime import UTC, timedelta
from io import TextIOWrapper
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.ai.dataset import (
    FIXED_LEAD_HOURS,
    MAX_ROWS,
    RESEARCH_HORIZON_HOURS,
    WEATHER_FIELDS,
    Gates,
    Sample,
    calendar_fields,
    dataset_fingerprint,
    digest,
    readiness,
)

IST = ZoneInfo("Asia/Kolkata")


def hourly_observations(rows, bounds, counts):
    """Keep independent station-time samples at a predeclared hourly cadence."""
    west, south, east, north = bounds
    times = defaultdict(list)
    for row in rows:
        point = row.point
        if not (west <= point.longitude <= east and south <= point.latitude <= north):
            counts["outside_region"] += 1
            continue
        if (
            row.target in {"pm25", "pm10"} and row.value < 0
        ) or "provider_flagged" in row.quality_flags:
            counts["invalid_or_flagged"] += 1
            continue
        stamp = row.observed_at.astimezone(UTC)
        if row.source == "openaq_archive":
            local = stamp.astimezone(IST)
            if (local.minute, local.second, local.microsecond) != (0, 0, 0):
                counts["off_hour_archive_measurement"] += 1
                continue
        times[row.station, row.target, stamp].append(row)
    hourly = {}
    for (station, target, stamp), values in sorted(times.items()):
        if len({(x.value, x.point.latitude, x.point.longitude) for x in values}) != 1:
            counts["conflicting_sensor_time"] += len(values)
            continue
        counts["equivalent_duplicates"] += len(values) - 1
        key = station, target, stamp.replace(minute=0, second=0, microsecond=0)
        if key in hourly:
            counts["additional_reports_same_hour"] += 1
            continue
        hourly[key] = min(values, key=lambda x: x.sensor)
    return list(hourly.values())


def fixed_lead_samples(rows, forecast, counts):
    if len(rows) > MAX_ROWS:
        raise ValueError("Target exceeds the bounded training row budget.")
    for row in sorted(rows, key=lambda x: (x.observed_at, x.station)):
        stamp = row.observed_at.astimezone(UTC)
        anchor = stamp.replace(minute=0, second=0, microsecond=0)
        match = forecast.get(row.station, {}).get(anchor)
        if match is None:
            counts["unmatched_forecast"] += 1
            continue
        features, metadata = match
        if any(features.get(field) is None for field in WEATHER_FIELDS):
            counts["missing_required_forecast"] += 1
            continue
        yield Sample(
            observation=row,
            initialized_at=None,
            valid_at=stamp,
            feature_available_at=stamp - timedelta(hours=RESEARCH_HORIZON_HOURS),
            feature_group=digest(["previous_runs", anchor.date().isoformat()]),
            features=features | calendar_fields(stamp, FIXED_LEAD_HOURS),
            forecast_source=metadata
            | {
                "predictor_valid_at": anchor.isoformat(),
                "nominal_forecast_lead_hours": FIXED_LEAD_HOURS,
                "assumed_prediction_horizon_hours": RESEARCH_HORIZON_HOURS,
                "published_at": None,
                "availability_verified": False,
                "availability_policy": "Nominal 48h provider lead; assumed available by 24h prediction cutoff",
                "alignment": "preceding_utc_hour_without_interpolation",
            },
        )


def write_dataset(folder, rows):
    folder.mkdir(parents=True, exist_ok=True)
    schema = (
        "sample_id",
        "station",
        "sensor",
        "latitude",
        "longitude",
        "source",
        "target",
        "value",
        "unit",
        "valid_at",
        "predictor_valid_at",
        "assumed_cutoff",
        "feature_group",
    )
    feature_names = sorted({field for row in rows for field in row.features})
    for name in ("samples.jsonl.gz", "samples.csv.gz"):
        destination = folder / name
        temporary = folder / f"{uuid4().hex}.tmp"
        try:
            with (
                temporary.open("wb") as raw,
                gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed,
                TextIOWrapper(compressed, encoding="utf-8", newline="") as stream,
            ):
                if name == "samples.csv.gz":
                    writer = csv.writer(stream)
                    writer.writerow(schema + tuple(feature_names))
                    for row in rows:
                        obs = row.observation
                        writer.writerow(
                            (
                                row.id,
                                obs.station,
                                obs.sensor,
                                obs.point.latitude,
                                obs.point.longitude,
                                obs.source,
                                obs.target,
                                obs.value,
                                obs.unit,
                                row.valid_at.isoformat(),
                                row.forecast_source["predictor_valid_at"],
                                row.feature_available_at.isoformat(),
                                row.feature_group,
                                *(row.features.get(name) for name in feature_names),
                            )
                        )
                else:
                    for row in rows:
                        stream.write(row.model_dump_json() + "\n")
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
    return readiness(rows, Gates()) | {
        "fingerprint": dataset_fingerprint(rows),
        "actual_run_count": None,
        "proxy_calibration_groups": len({row.feature_group for row in rows}),
        "first_valid": min((row.valid_at.isoformat() for row in rows), default=None),
        "last_valid": max((row.valid_at.isoformat() for row in rows), default=None),
    }


def read_dataset(path):
    result = []
    with gzip.open(path, "rb") as stream:
        while line := stream.readline(32_769):
            if len(line) > 32_768 or len(result) >= MAX_ROWS:
                raise ValueError("Dataset exceeds the bounded row or line budget.")
            result.append(Sample.model_validate_json(line))
    return result
