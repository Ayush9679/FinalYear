import os
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import make_engine
from app.main import create_app
from app.models.environment import EnvironmentalDataset
from app.providers.environment_http import EnvironmentalHTTP
from app.providers.open_meteo import OpenMeteo
from app.providers.openaq import OpenAQ
from app.repositories.environment import dataset_identity, store_dataset
from app.schemas.environment import Column, Point, Provenance, Series, parse_time

provider_live = [
    pytest.mark.environment_live,
    pytest.mark.skipif(os.getenv("ECONAV_LIVE_ENV_TESTS") != "1", reason="Opt-in provider calls"),
]
DELHI = Point(latitude=28.6328, longitude=77.2197)
NOIDA = Point(latitude=28.5355, longitude=77.391)
GURUGRAM = Point(latitude=28.4595, longitude=77.0266)


@provider_live[0]
@provider_live[1]
@pytest.mark.parametrize("place", ["delhi", "noida", "gurugram"])
async def test_live_mobile_environment(place, client_for):
    settings = get_settings().model_copy(update={"ENVIRONMENT": "testing"})
    point = {"delhi": DELHI, "noida": NOIDA, "gurugram": GURUGRAM}[place]
    async with client_for(create_app(settings)) as client:
        params = point.model_dump()
        path = "/current" if place == "delhi" else "/forecast"
        if path == "/forecast":
            params["hours"] = 3
        result = await client.get("/api/v1/environment" + path, params=params)
        assert result.status_code == 200
        data = result.json()
        assert data["status"] == "available"
        weather = data["weather"]["data"]["data"]
        pollution = data["air_quality"]["data"]["data"]
        assert weather["parameters"]["temperature_2m"]["unit"] == "\u00b0C"
        assert weather["parameters"]["temperature_2m"]["values"][0] is not None
        assert weather["parameters"]["wind_speed_10m"]["unit"] == "m/s"
        assert pollution["parameters"]["pm2_5"]["unit"] == "\u00b5g/m\u00b3"
        assert pollution["parameters"]["pm2_5"]["values"][0] is not None
        assert pollution["parameters"]["us_aqi"]["aqi_standard"] == "US"
        assert pollution["source"]["spatial_resolution_m"] == 45000
        assert weather["source"]["attribution"] and pollution["source"]["attribution"]
        assert weather["valid_times"][0].endswith("Z")
        assert len(weather["valid_times"]) == (1 if path == "/current" else 3)
        if place == "delhi":
            cached = (await client.get("/api/v1/environment" + path, params=params)).json()
            assert (
                cached["weather"]["data"]["cache"]
                == cached["air_quality"]["data"]["cache"]
                == "hit"
            )


@provider_live[0]
@provider_live[1]
@pytest.mark.parametrize("product", ["archive", "historical_forecast", "single_run"])
async def test_live_history(product):
    day = date(2025, 6, 1)
    run = parse_time("2025-06-01T00:00:00Z") if product == "single_run" else None
    async with httpx.AsyncClient() as client:
        provider = OpenMeteo(EnvironmentalHTTP(client, get_settings()))
        result = await provider.series(
            product,
            [DELHI, NOIDA] if product == "archive" else [GURUGRAM],
            start=day,
            end=day,
            variables=("temperature_2m", "wind_speed_10m"),
            run=run,
        )
    assert len(result) == (2 if product == "archive" else 1)
    for series in result:
        assert len(series.valid_times) >= 24
        assert series.parameters["temperature_2m"].unit == "\u00b0C"
        assert series.parameters["temperature_2m"].values[0] is not None
        assert series.source.initialized_at == run
        assert (series.lead_seconds is not None) == (run is not None)
        assert series.source.classification == (
            "REANALYSIS" if product == "archive" else "FORECAST"
        )


@provider_live[0]
@provider_live[1]
async def test_live_openaq_if_configured():
    settings = get_settings()
    if not settings.OPENAQ_ENABLED or not settings.OPENAQ_API_KEY:
        pytest.skip("OpenAQ key/provider is not configured")
    async with httpx.AsyncClient() as client:
        provider = OpenAQ(EnvironmentalHTTP(client, settings))
        page = await provider.stations(DELHI, 25000, 1, 5)
        site = next((item for item in page.results if item.sensors and item.last_observation), None)
        if site is None:
            pytest.skip("No Delhi station with sensors and timestamp matched the bounded search")
        info = await provider.station(site.id)
        latest = await provider.latest(info, 1, 5)
        assert latest.source.classification == "OBSERVED"
        if latest.results:
            reading = latest.results[0]
            await provider.history(
                info,
                reading.sensor_id,
                reading.valid_at - timedelta(days=1),
                reading.valid_at,
                1,
                5,
                hourly=False,
            )


@pytest.mark.live
@pytest.mark.skipif(os.getenv("ECONAV_LIVE_DB_TESTS") != "1", reason="Opt-in isolated database")
async def test_live_database_idempotency_and_forecast_runs():
    cfg = get_settings().model_copy(update={"ENVIRONMENT": "testing"})
    engine = make_engine(cfg, cfg.migration_database_url())
    now = datetime.now(UTC)
    initiated = now - timedelta(hours=3)
    dataset = Series(
        source=Provenance(
            provider="open_meteo",
            product="test_fixture",
            classification="FORECAST",
            attribution="Synthetic database test fixture",
            retrieved_at=now,
            initialized_at=initiated,
        ),
        requested=DELHI,
        source_point=DELHI,
        valid_times=[now],
        temporal_resolution_seconds=3600,
        lead_seconds=[10800],
        parameters={"temperature_2m": Column(unit="K", upstream_unit="K", values=[1])},
    )
    try:
        async with async_sessionmaker(engine)() as db:
            try:
                assert await store_dataset(db, dataset)
                later = dataset.model_copy(
                    update={
                        "source": dataset.source.model_copy(
                            update={"retrieved_at": now + timedelta(seconds=1)}
                        )
                    }
                )
                assert not await store_dataset(db, later)
                other_run = dataset.model_copy(
                    update={
                        "source": dataset.source.model_copy(
                            update={"initialized_at": initiated - timedelta(hours=1)}
                        ),
                        "lead_seconds": [14400],
                    }
                )
                assert await store_dataset(db, other_run)
                fingerprints = [dataset_identity(value)[0] for value in (dataset, other_run)]
                records = (
                    await db.scalars(
                        select(EnvironmentalDataset).where(
                            EnvironmentalDataset.fingerprint.in_(fingerprints)
                        )
                    )
                ).all()
                assert len(records) == 2
                assert len({item.initialized_at for item in records}) == 2
                assert all(item.payload["schema_version"] == 1 for item in records)
            finally:
                await db.rollback()
    finally:
        await engine.dispose()
