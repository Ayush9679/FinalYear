from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import pytest
from pydantic import ValidationError

from app.ai.acquisition import Download, acquire, cached
from app.ai.expansion import fixed_lead_samples, hourly_observations
from app.providers.noaa import temperatures


@pytest.mark.asyncio
async def test_public_download_resumes_without_another_request():
    requests = []

    async def public(request):
        assert "authorization" not in request.headers
        requests.append(request)
        return httpx.Response(200, content=b"weather")

    with TemporaryDirectory(prefix="econav-acquire-", dir=Path.cwd()) as directory:
        item = Download("https://example.test/input", Path(directory) / "source.psv", 10)
        async with httpx.AsyncClient(transport=httpx.MockTransport(public)) as client:
            parameters = dict(requests=1, byte_budget=10, seconds=5, workers=1)
            assert (await acquire(client, [item], **parameters))["downloaded"] == 1
            assert (await acquire(client, [item], **parameters))["reused"] == 1
        assert len(requests) == 1 and cached(item)["bytes"] == 7
        item.path.write_bytes(b"altered")
        with pytest.raises(ValueError, match="checksum"):
            cached(item)


def test_ghcnh_quality_and_fixed_lead_cutoff():
    data = (
        b"STATION|DATE|LATITUDE|LONGITUDE|temperature|temperature_Quality_Code\n"
        b"INI0000VIDP|2026-01-02T09:15:00|28.5665|77.1031|14.5|\n"
        b"INI0000VIDP|2026-01-02T09:30:00|28.5665|77.1031|15|\n"
        b"INI0000VIDP|2026-01-02T10:00:00|28.5665|77.1031|90|X\n"
    )
    rows, summary = temperatures(
        data,
        "INI0000VIDP",
        {"point": {"latitude": 28.5665, "longitude": 77.1031}},
        2026,
        date(2026, 1, 1),
        date(2026, 1, 3),
    )
    assert summary["flagged_temperature"] == 1
    counts = Counter()
    rows = hourly_observations(rows, (76, 28, 78, 29), counts)
    assert [row.value for row in rows] == [14.5]
    assert counts["additional_reports_same_hour"] == 1
    at = datetime(2026, 1, 2, 9, tzinfo=UTC)
    columns = dict.fromkeys(
        ("temperature_2m", "relative_humidity_2m", "wind_speed_10m", "surface_pressure"),
        14.0,
    )
    forecast = {
        rows[0].station: {at: (columns, {"product": "previous_runs", "classification": "FORECAST"})}
    }
    (sample,) = fixed_lead_samples(rows, forecast, counts)
    assert sample.initialized_at is None and sample.features["lead_hours"] == 48
    assert sample.feature_available_at == sample.valid_at - timedelta(hours=24)
    with pytest.raises(ValidationError, match="fixed-lead"):
        type(sample).model_validate(sample.model_dump() | {"initialized_at": at})
