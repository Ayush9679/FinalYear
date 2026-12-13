from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError
from shapely.geometry import LineString, box, mapping

from app.providers.environment_http import ProviderError
from app.schemas.environment import Cached, Column, Point, Provenance, Series
from app.services.risk.background import fetch_background, select_background, unavailable
from app.services.risk.grid import aggregate, make_grid
from app.services.risk.scoring import Weights, category, components, score, sensitivity
from app.services.risk.snapshot import build_snapshot, identity
from app.api.v1.endpoints.risk import has_usable_scores

NOW = datetime(2025, 6, 1, 9, tzinfo=UTC)
LOCATION = Point(latitude=28.63, longitude=77.21)


def source(product="weather", classification="FORECAST", init=None, now=NOW):
    params = (
        {
            "temperature_2m": [34, 35],
            "relative_humidity_2m": [45, 48],
            "shortwave_radiation": [400, 500],
        }
        if product != "air_quality"
        else {"pm2_5": [20, 25], "pm10": [60, 65]}
    )
    return Series(
        source=Provenance(
            provider="open_meteo",
            product=product,
            classification=classification,
            attribution="test",
            retrieved_at=now,
            initialized_at=init,
            spatial_resolution_m=45000 if product == "air_quality" else None,
        ),
        requested=LOCATION,
        source_point=Point(latitude=28.75, longitude=77.25),
        temporal_resolution_seconds=3600,
        valid_times=[now, now + timedelta(hours=1)],
        lead_seconds=[3600, 7200] if init else None,
        parameters={
            key: Column(unit="test", upstream_unit=None, values=values)
            for key, values in params.items()
        },
    )


def test_time_alignment_earlier_tie_stale_and_archived_run():
    run = NOW - timedelta(hours=1)
    series = source("single_run", init=run)
    tied = select_background(series, NOW + timedelta(minutes=30), NOW, 3600, historical=True)
    assert tied["temporal_offset_seconds"] == -1800
    assert tied["lead_seconds"] == 3600 and tied["source"]["initialized_at"].endswith("Z")
    assert tied["provider_grid_point"] != tied["requested_point"]
    gap = select_background(series, NOW + timedelta(hours=2), NOW, 3600, historical=True)
    assert gap["status"] == "unavailable" and gap["parameters"]["temperature_2m"]["value"] is None
    stale = select_background(
        series, NOW, NOW + timedelta(hours=2), 3600, fresh=False, cache="stale"
    )
    assert stale["status"] == "stale" and stale["parameters"]["temperature_2m"]["value"] is None
    later = series.model_copy(
        update={
            "source": series.source.model_copy(update={"retrieved_at": NOW + timedelta(seconds=10)})
        }
    )
    assert (
        select_background(later, NOW + timedelta(minutes=30), NOW, 3600, historical=True)[
            "fingerprint"
        ]
        == tied["fingerprint"]
    )
    revised = series.model_copy(
        update={
            "source": series.source.model_copy(update={"initialized_at": run - timedelta(hours=1)})
        }
    )
    assert (
        select_background(revised, NOW + timedelta(minutes=30), NOW, 3600, historical=True)[
            "fingerprint"
        ]
        != tied["fingerprint"]
    )


def test_hourly_provider_interval_contains_quarter_hour_snapshot_without_relaxing_freshness():
    series = source(now=NOW)
    selected = select_background(
        series,
        NOW + timedelta(minutes=45),
        NOW + timedelta(minutes=45),
        3600,
        fresh=True,
    )
    assert selected["status"] == "available"
    assert datetime.fromisoformat(
    selected["valid_at"].replace("Z", "+00:00")
    ) == NOW
    assert selected["temporal_offset_seconds"] == -2700
    assert "temporal_gap" not in selected["source"]["quality_flags"]

    stale = select_background(
        series,
        NOW + timedelta(minutes=45),
        NOW + timedelta(hours=2),
        3600,
        fresh=True,
    )
    assert stale["status"] == "stale"
    assert stale["parameters"]["temperature_2m"]["value"] is None


def test_snapshot_usability_requires_real_ehes_scores_but_not_pollution_metadata():
    assert not has_usable_scores({"summary": {"valid_scores": 0}})
    assert has_usable_scores({"summary": {"valid_scores": 1}})


@pytest.mark.parametrize("mode", ["current", "forecast", "historical"])
async def test_provider_modes_and_partial_failure(settings, mode):
    from types import SimpleNamespace

    calls = []
    now = datetime.now(UTC)
    requested = (
        now if mode == "current" else now + timedelta(minutes=1) if mode == "forecast" else NOW
    )

    async def get_live(product, point, **kwargs):
        calls.append(product)
        if product == "air_quality":
            raise ProviderError("UPSTREAM", transient=True)
        data = source(classification="MODEL_ESTIMATE" if kwargs["current"] else "FORECAST", now=now)
        return Cached(freshness="fresh", cache="miss", cache_age_seconds=0, data=data)

    async def get_history(product, points, **kwargs):
        calls.append(product)
        return [source(product, "REANALYSIS")]

    engine = SimpleNamespace(
        settings=settings, series=get_live, meteo=SimpleNamespace(series=get_history)
    )
    result = await fetch_background(engine, LOCATION, mode, requested, 2)
    assert result["air_quality"]["status"] == "unavailable"
    assert result["weather"]["status"] == "available"
    assert set(calls) == ({"archive"} if mode == "historical" else {"weather", "air_quality"})


async def test_complete_background_failure(settings):
    from types import SimpleNamespace

    async def unusable(*args, **kwargs):
        raise ProviderError("UPSTREAM", transient=True)

    with pytest.raises(ValueError, match="No temporally valid"):
        await fetch_background(
            SimpleNamespace(settings=settings, series=unusable),
            LOCATION,
            "current",
            datetime.now(UTC),
            2,
        )


def test_scoring_weights_night_categories_and_missing_values():
    weights = Weights()
    thermal = {"heat_index_c": 45}
    weather = {"parameters": {"shortwave_radiation": {"value": 0}, "is_day": {"value": 0}}}
    context = {"mapped_green_area_fraction": 0.2, "covered_buffer_fraction": 1}
    parts = components(thermal, weather, context)
    assert parts == {"thermal": 1, "solar": 0, "geography": 0.8}
    value, contributions = score(parts, weights)
    assert value == 72 and contributions == {"thermal": 60, "solar": 0, "geography": 12}
    assert [category(v) for v in (0, 25, 25.01, 50, 50.01, 75, 75.01, 100, None)] == [
        "lower",
        "lower",
        "moderate",
        "moderate",
        "higher",
        "higher",
        "very_high",
        "very_high",
        "unavailable",
    ]
    with pytest.raises(ValidationError):
        Weights(thermal=0.9)
    dropped = components(thermal, weather, context | {"boundary_truncated": True})
    assert dropped["geography"] is None and score(dropped, weights)[0] is None
    scenarios = {"a": parts, "b": dropped}
    result = sensitivity(scenarios, weights)
    assert result == sensitivity(scenarios, weights)
    assert result["baseline"]["unavailable"] == 1


def test_snapshot_grid_and_physical_deduplication():
    boundary = box(77.213, 28.63, 77.215, 28.632)
    shape = [(77.2135, 28.6305), (77.2145, 28.6315)]
    context = {"50": {"mapped_green_area_fraction": 0.2, "covered_buffer_fraction": 1}}
    edges = [
        {"id": uuid4(), "geometry": LineString(coords), "context": context, "length_m": 100}
        for coords in (shape, list(reversed(shape)))
    ]
    study = {
        "slug": "fixture",
        "version": "a" * 64,
        "boundary": mapping(boundary),
        "attribution": "test",
    }
    background = {
        "weather": select_background(source(), NOW, NOW, 3600),
        "air_quality": unavailable("test"),
    }
    manifest, roads, grid = build_snapshot(
        study, boundary, edges, background, "historical", NOW, 100, Weights(), 100
    )
    assert manifest["metric_crs"] == "EPSG:32643"
    assert (
        manifest["summary"]["directed_edges"] == 2
        and manifest["summary"]["physical_geometries"] == 1
    )
    assert manifest["summary"]["valid_scores"] == 2 and manifest["summary"]["quality"] == {
        "partial": 2
    }
    assert roads[0]["score"] == roads[1]["score"]
    assert all(cell["geometry"].is_valid and cell["area_m2"] <= 10000.000001 for cell in grid)
    assert any(cell["score"] is None for cell in grid)
    occupied = [cell for cell in grid if cell["score"] is not None]
    assert occupied and all(cell["score"] == pytest.approx(roads[0]["score"]) for cell in occupied)
    assert identity(study, background, "historical", NOW, 100, Weights()) == manifest["id"]


async def test_api_validation_and_schema(app, client_for):
    async with client_for(app) as client:
        params = {
            "west": 77.213,
            "east": 77.226,
            "south": 28.628,
            "north": 28.639,
            "study_area_id": "connaught-place",
        }
        base = "/api/v1/environment"
        for query in (
            {"grid_size_m": 120},
            {"at": "2025-06-01T09:00:00"},
            {"layer": "invented"},
            {"limit": 101},
            {"west": 76},
        ):
            result = await client.get(base + "/heatmap", params=params | query)
            assert result.status_code == 422
        schema = (await client.get("/openapi.json")).json()
        assert base + "/pollution-map" in schema["paths"]
        assert "security" not in schema["paths"][base + "/heatmap"]["get"]
        for _ in range(25):
            assert (
                await client.get(base + "/heatmap", params=params | {"layer": "invented"})
            ).status_code == 422
        assert (await client.get(base + "/heatmap", params=params)).status_code == 429


@pytest.mark.parametrize("size", [50, 100, 250])
def test_clipped_grid_conserves_area(size):
    boundary = box(0, 0, 101, 99)
    cells = make_grid(boundary, size, 25)
    assert sum(shape.area for _, shape in cells) == pytest.approx(boundary.area)
    assert len({identifier for identifier, _ in cells}) == len(cells)


def test_cell_border_does_not_duplicate_road_length():
    cells = make_grid(box(0, 0, 200, 100), 100, 4)

    def identity(x, y):
        return x, y

    results = aggregate(cells, [(LineString([(100, 0), (100, 100)]), 30)], identity)
    assert sum(row["details"]["road_length_m"] for row in results) == 100
    assert [row["score"] for row in results] == [30, None]
    with pytest.raises(ValueError, match="budget"):
        make_grid(box(0, 0, 200, 100), 50, 4)


def test_numeric_environment_grid_setting(monkeypatch, settings):
    monkeypatch.setenv("RISK_DEFAULT_GRID_SIZE_METERS", "50")
    selected = type(settings)(_env_file=None, DATABASE_URL=settings.DATABASE_URL)
    assert selected.RISK_DEFAULT_GRID_SIZE_METERS == 50
