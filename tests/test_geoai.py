from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from pydantic import ValidationError

from app.ai.dataset import (
    ONLINE_FEATURES,
    ExtraFeature,
    Gates,
    Observation,
    RunPublication,
    Sample,
    build,
    split,
)
from app.ai.inference import evaluate_artifact
from app.ai.registry import load, save, transition
from app.ai.spatial import landsat_temperature, ndvi
from app.ai.training import calibrate, train
from app.providers.research_data import archive_day
from app.providers.satellite import RangeRaster, trusted_asset
from app.schemas.environment import Cached, Column, Point, Provenance, Series

STAMP = datetime(2025, 6, 1, 9, tzinfo=UTC)
POINT = Point(latitude=28.63576, longitude=77.22445)


def test_cog_range_reader():
    data = bytes(range(40))

    def serve(request):
        start, stop = (int(part) for part in request.headers["Range"][6:].split("-"))
        stop = min(stop, len(data) - 1)
        return httpx.Response(
            206,
            headers={"Content-Range": f"bytes {start}-{stop}/{len(data)}"},
            stream=httpx.ByteStream(data[start : stop + 1]),
        )

    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        with RangeRaster(client, "https://example.invalid/asset.tif") as file:
            assert file.seek(-4, 2) == 36
            assert file.read(9) == data[-4:]
            assert file.read(1) == b""
        with pytest.raises(OSError, match="byte range"):
            with httpx.Client(
                transport=httpx.MockTransport(lambda request: httpx.Response(200, content=data))
            ) as unbounded:
                RangeRaster(unbounded, "https://example.invalid/asset.tif")


def obs(at=STAMP, source="openaq_archive"):
    return Observation(
        station="station-1",
        sensor="sensor-1",
        point=POINT,
        target="pm25",
        value=50,
        unit="\u00b5g/m\u00b3",
        observed_at=at,
        source=source,
        attribution="test",
        license="test-only",
    )


def forecast(init=STAMP - timedelta(hours=12), product="single_run"):
    return Series(
        source=Provenance(
            provider="open_meteo",
            product=product,
            classification="FORECAST",
            retrieved_at=STAMP,
            initialized_at=init,
            attribution="fixture",
        ),
        requested=POINT,
        source_point=POINT,
        temporal_resolution_seconds=3600,
        valid_times=[STAMP, STAMP + timedelta(hours=1)],
        parameters={
            name: Column(unit="fixture", upstream_unit=None, values=[20, 22])
            for name in ONLINE_FEATURES[:4]
        },
    )


def test_independent_rows_and_no_future_auxiliary_features():
    observation = obs(STAMP + timedelta(minutes=30))
    extra = {
        "station-1": {"satellite": ExtraFeature(value=0.3, available_at=STAMP, source="fixture")}
    }
    rows, counters = build([observation, observation], {"station-1": [forecast()]}, "pm25", extra)
    (row,) = rows
    assert counters["duplicates_removed"] == 1
    assert row.features["temperature_2m"] == 21
    assert row.forecast_source["alignment"] == "within_issued_run_linear"
    assert "satellite" not in row.features
    assert row.feature_available_at == row.initialized_at
    issued = forecast()
    issued.source.source_model = "Fixture IFS"
    publication = RunPublication(
        model="Fixture IFS",
        initialized_at=row.initialized_at,
        published_at=STAMP,
        evidence="https://example.invalid/issue-log",
    )
    verified, _ = build(
        [observation],
        {"station-1": [issued]},
        "pm25",
        extra,
        {("Fixture IFS", row.initialized_at): publication},
    )
    assert verified[0].feature_available_at == STAMP
    assert verified[0].forecast_source["availability_verified"]
    assert verified[0].features["satellite"] == 0.3
    conflict = observation.model_copy(update={"value": 51})
    assert not build([observation, conflict], {"station-1": [forecast()]}, "pm25")[0]
    assert not build(
        [observation], {"station-1": [forecast(product="historical_forecast")]}, "pm25"
    )[0]
    assert not build(
        [observation], {"station-1": [forecast(init=STAMP + timedelta(hours=1))]}, "pm25"
    )[0]
    with pytest.raises(ValidationError):
        Sample.model_validate(
            row.model_dump() | {"feature_available_at": STAMP + timedelta(hours=2)}
        )


def synthetic_rows():
    # Explicitly synthetic fixtures exercise software only.
    rows = []
    for day in range(80):
        stamp = STAMP + timedelta(days=day)
        for site in range(5):
            emission = 15 + day % 20 * 3 + site
            point = Point(latitude=28.6 + site * 0.02, longitude=77.2)
            row = obs(stamp, "synthetic_test").model_copy(
                update={
                    "station": f"fixture-{site}",
                    "point": point,
                    "value": emission,
                }
            )
            rows.append(
                Sample(
                    observation=row,
                    initialized_at=stamp - timedelta(hours=12),
                    valid_at=stamp,
                    feature_available_at=stamp - timedelta(hours=12),
                    feature_group=f"run-{day}",
                    forecast_source={"classification": "FORECAST"},
                    features={
                        key: float(emission + (i * day) % 4)
                        for i, key in enumerate(ONLINE_FEATURES)
                    }
                    | {"lead_hours": 12},
                )
            )
    return rows


def test_training_split_evaluation_and_registry_hash():
    rows = synthetic_rows()
    trial = split(rows, 42)
    assert max(row.valid_at for row in trial["train"]) < min(
        row.valid_at for row in trial["calibration"]
    )
    assert {row.feature_group for row in trial["train"]}.isdisjoint(
        row.feature_group for row in trial["calibration"]
    )
    assert {row.observation.station for row in trial["train"]}.isdisjoint(
        row.observation.station for row in trial["spatial_test"]
    )
    assert {row.feature_group for row in trial["temporal_test"]}.isdisjoint(
        row.feature_group for row in trial["spatial_test"]
    )
    card, predictions = train(
        rows, Gates(samples=20, days=20, months=1, split_rows=5), tree_count=8
    )
    assert predictions and card["interval"]["calibration_blocks"] >= 10
    assert set(card["evaluation"]) == {"temporal_test", "spatial_test"}
    assert len(card["robustness"]["results"]) == 6 and not card["eligible_for_approval"]
    with TemporaryDirectory(prefix="econav-geoai-") as directory:
        root = Path(directory)
        identifier = save(root, card, predictions)
        model_card, artifact = load(root, identifier)
        value, status = evaluate_artifact(model_card, artifact, trial["train"][0].features)
        assert value is not None and status == "experimental"
        assert evaluate_artifact(model_card, artifact, {})[1] == "insufficient_features"
        assert (
            evaluate_artifact(model_card, artifact, dict.fromkeys(ONLINE_FEATURES, 1000))[1]
            == "outside_evaluated_domain"
        )
        with pytest.raises(ValueError, match="approval"):
            transition(root, identifier, "approved")
        (root / identifier / "model.json").write_text("{}")
        with pytest.raises(ValueError, match="integrity"):
            load(root, identifier)


def test_finite_sample_calibration_and_satellite_masks():
    actual = np.arange(10)
    estimated = np.zeros(10)
    assert calibrate(actual, estimated, list(range(10)), 0.9) == (9, 10)
    with pytest.raises(ValueError):
        calibrate(actual, estimated, ["one"] * 10, 0.9)
    result = ndvi(
        [1000, 0, 1000],
        [3000, 2000, 3000],
        [4, 4, 9],
        red_scale=0.0001,
        red_offset=0,
        nir_scale=0.0001,
        nir_offset=0,
    )
    assert result[0] == pytest.approx(0.5) and np.isnan(result[1:]).all()
    land = landsat_temperature([45000, 45000, 0], [0, 1 << 3, 0])
    assert land[0] == pytest.approx(29.6609)
    assert np.isnan(land[1:]).all()
    with pytest.raises(ValueError, match="Untrusted"):
        trusted_asset({"assets": {"red": {"href": "https://example.invalid/band.tif"}}}, "red")


async def test_public_archive_parsing_and_bounds():
    import gzip

    data = (
        "location_id,sensors_id,location,datetime,lat,lon,parameter,units,value\n"
        "8118,23534,Delhi,2026-01-01T01:00:00+05:30,28.63576,77.22445,pm25,ug/m3,291\n"
    )

    async def fixture(request):
        assert request.url.host == "openaq-data-archive.s3.amazonaws.com"
        assert request.url.path.endswith("location-8118-20260101.csv.gz")
        return httpx.Response(200, content=gzip.compress(data.encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
        records, meta = await archive_day(client, 8118, datetime(2026, 1, 1).date())
        assert records[0].sensor == "23534" and meta["measurement_rows"] == 1
        assert records[0].observed_at.astimezone(UTC).hour == 19


async def test_public_fallback_and_batch_contract(app, client_for):
    async with client_for(app) as client:
        service = app.state.predictions

        async def unavailable_cards():
            return []

        service.cards = unavailable_cards
        request = {
            "parameter": "air_temperature",
            "valid_at": datetime.now(UTC).isoformat(),
            "location": POINT.model_dump(),
        }
        result = await client.post("/api/v1/environment/predict", json=request)
        assert result.status_code == 200 and result.json()["status"] == "model_unavailable"
        assert result.json()["prediction"] is None

        async def available(*args, **kwargs):
            now = datetime.now(UTC)
            item = forecast().model_copy(update={"valid_times": [now, now + timedelta(hours=1)]})
            return Cached(freshness="fresh", cache="miss", cache_age_seconds=0, data=item)

        service.environment = SimpleNamespace(series=available)
        result = await client.post(
            "/api/v1/environment/predict", json=request | {"include_baseline": True}
        )
        assert result.status_code == 200 and result.json()["status"] == "regional_baseline"
        assert result.json()["baseline"]["value"] == 20 and result.json()["prediction"] is None
        payload = {key: value for key, value in request.items() if key != "location"}
        batch = await client.post(
            "/api/v1/environment/predict/batch",
            json=payload | {"locations": [POINT.model_dump()] * 2},
        )
        assert batch.status_code == 200 and len(batch.json()) == 2
        assert (
            await client.post(
                "/api/v1/environment/predict/batch",
                json=payload | {"locations": [POINT.model_dump()] * 11},
            )
        ).status_code == 422
        schema = (await client.get("/openapi.json")).json()
        assert "/api/v1/ai/models/{model_id}" in schema["paths"]
