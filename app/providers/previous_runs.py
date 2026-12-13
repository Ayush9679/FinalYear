"""Fixed-lead Open-Meteo weather forecasts for offline research."""

from datetime import timedelta
from urllib.parse import urlencode

from app.ai.dataset import FIXED_LEAD_HOURS, WEATHER_FIELDS
from app.providers.open_meteo import normalize

ENDPOINT = "https://previous-runs-api.open-meteo.com/v1/forecast"
SUFFIX = f"_previous_day{FIXED_LEAD_HOURS // 24}"


def batches(points, start, end):
    names = sorted(points)
    for index in range(0, len(names), 5):
        batch = names[index : index + 5]
        day = start
        while day <= end:
            last = min(day + timedelta(days=13), end)
            query = {
                "latitude": ",".join(str(points[name].latitude) for name in batch),
                "longitude": ",".join(str(points[name].longitude) for name in batch),
                "models": "ecmwf_ifs",
                "hourly": ",".join(name + SUFFIX for name in WEATHER_FIELDS),
                "start_date": day.isoformat(),
                "end_date": last.isoformat(),
                "timezone": "GMT",
            }
            yield batch, ENDPOINT + "?" + urlencode(query)
            day = last + timedelta(days=1)


def unpack(raw, points, retrieved):
    returned = raw if isinstance(raw, list) else [raw]
    for point, record in zip(points, returned, strict=True):
        adapted = dict(record)
        for key in ("hourly", "hourly_units"):
            adapted[key] = {name.removesuffix(SUFFIX): value for name, value in record[key].items()}
        series = normalize(adapted, point, "previous_runs", False, WEATHER_FIELDS, retrieved, None)
        if (
            series.source_point is None
            or abs(series.source_point.latitude - point.latitude) > 0.25
            or abs(series.source_point.longitude - point.longitude) > 0.25
        ):
            raise ValueError("Unexpected upstream grid relative to requested station.")
        flags = [
            f for f in series.source.quality_flags if f != "exact_model_and_resolution_unknown"
        ]
        yield series.model_copy(
            update={
                "source": series.source.model_copy(
                    update={
                        "source_model": "ECMWF IFS HRES",
                        "model_selection": "ecmwf_ifs",
                        "spatial_resolution_m": 9000,
                        "attribution": "Open-Meteo and ECMWF",
                        "quality_flags": flags + ["fixed_lead_archive", "publication_time_unknown"],
                    }
                )
            }
        )
