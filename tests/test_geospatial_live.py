import asyncio
import os
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker
from test_geospatial import BBOX, FIXTURE, PREFIX

from app.api.dependencies.auth import get_db
from app.core.config import get_settings
from app.core.database import make_engine
from app.main import create_app
from app.models.geospatial import GeoDataset, PedestrianEdge
from app.providers.osm import OSMSource
from app.repositories.geospatial import persist
from app.services.geospatial import acquisition_boundary, bounds_polygon, build, study_boundary

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("ECONAV_LIVE_DB_TESTS") != "1", reason="Opt-in PostGIS integration"
    ),
]


@pytest.fixture
async def guarded():
    settings = get_settings().model_copy(update={"ENVIRONMENT": "testing"})
    engine = make_engine(settings, settings.migration_database_url())
    try:
        yield settings, async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def test_postgis_persistence_activation_and_mobile_contract(guarded, client_for):
    settings, sessions = guarded
    slug = "geo-test-" + uuid4().hex
    boundary, area = study_boundary(bounds_polygon(BBOX), 3)
    extent = acquisition_boundary(boundary, 100)

    def snapshot(radii):
        return build(
            OSMSource(FIXTURE, "synthetic_test", datetime.now(UTC)),
            slug,
            "Fixture",
            boundary,
            area,
            extent,
            radii,
            100,
        )

    first = await asyncio.to_thread(snapshot, (25,))
    second = await asyncio.to_thread(snapshot, (25, 50))
    async with sessions() as db:
        try:
            assert await persist(db, first, activate=True)
            assert not await persist(db, first, activate=True)
            assert await persist(db, second, activate=False)
            assert (
                await db.scalar(
                    select(GeoDataset.id).where(GeoDataset.study_slug == slug, GeoDataset.active)
                )
                == first.manifest["version"]
            )
            original = second.edges[0]["from_osm"]
            second.edges[0]["from_osm"] = -9999
            invalid = second.manifest["version"]
            second.manifest["version"] = "f" * 64
            with pytest.raises(IntegrityError):
                async with db.begin_nested():
                    await persist(db, second, activate=True)
            second.manifest["version"] = invalid
            second.edges[0]["from_osm"] = original
            assert await db.get(GeoDataset, "f" * 64) is None
            assert (
                await db.scalar(
                    select(GeoDataset.id).where(GeoDataset.study_slug == slug, GeoDataset.active)
                )
                == first.manifest["version"]
            )
            app = create_app(settings)

            async def same_transaction():
                yield db

            app.dependency_overrides[get_db] = same_transaction
            async with client_for(app) as client:
                query = {"latitude": 28.6331, "longitude": 77.2161, "study_area_id": slug}
                result = await client.get(PREFIX + "/coverage", params=query)
                assert result.status_code == 200 and result.json()["covered"]
                assert not (
                    await client.get(
                        PREFIX + "/coverage",
                        params={"latitude": 0, "longitude": 0, "study_area_id": slug},
                    )
                ).json()["covered"]
                assert (await client.get(PREFIX + "/study-areas/" + slug)).json()[
                    "version"
                ] == first.manifest["version"]
                assert (await client.get(PREFIX + "/study-areas")).status_code == 200
                result = await client.get(
                    PREFIX + "/network/nearest", params=query | {"radius_m": 50, "limit": 3}
                )
                assert result.status_code == 200
                item = result.json()["matches"][0]
                assert 0 < item["distance_m"] < 20
                assert item["closest_endpoint"]["osm_id"] in (item["from_osm"], item["to_osm"])
                assert item["snapped"]["coordinates"][0] == pytest.approx(77.2161, abs=0.00001)
                assert (
                    await client.get(PREFIX + "/network/nearest", params=query | {"radius_m": 1})
                ).status_code == 404
                context = await client.get(PREFIX + "/network/edges/" + item["id"] + "/features")
                assert list(context.json()["contexts"]) == ["25"]
                viewport = dict(zip(("west", "south", "east", "north"), BBOX, strict=True)) | {
                    "study_area_id": slug,
                    "limit": 1,
                }
                page1 = (await client.get(PREFIX + "/network/edges", params=viewport)).json()
                assert page1["type"] == "FeatureCollection" and page1["next_cursor"]
                page2 = (
                    await client.get(
                        PREFIX + "/network/edges",
                        params=viewport | {"cursor": page1["next_cursor"]},
                    )
                ).json()
                assert page1["features"][0]["id"] != page2["features"][0]["id"]
                result = await client.get(
                    PREFIX + "/features", params=viewport | {"category": "building"}
                )
                assert result.status_code == 200
                (feature,) = result.json()["features"]
                assert "building" in feature["properties"]["categories"]
            assert not await persist(db, second, activate=True)
            assert (
                await db.scalar(
                    select(GeoDataset.id).where(GeoDataset.study_slug == slug, GeoDataset.active)
                )
                == second.manifest["version"]
            )
            edge_versions = (
                await db.scalars(
                    select(PedestrianEdge.dataset_id).where(
                        PedestrianEdge.dataset_id.in_(
                            [first.manifest["version"], second.manifest["version"]]
                        )
                    )
                )
            ).all()
            assert len(edge_versions) == 10
        finally:
            await db.rollback()
    async with sessions() as db:
        assert await db.get(GeoDataset, first.manifest["version"]) is None
        count = await db.scalar(
            text(
                "SELECT count(*) FROM pg_indexes WHERE indexname IN ('ix_pedestrian_edges_geography','ix_geo_dataset_boundary','ix_geospatial_features_geom','ix_pedestrian_nodes_geom')"
            )
        )
        assert count == 4


async def test_real_study_snapshot(guarded, client_for):
    if os.getenv("ECONAV_LIVE_GEO_TESTS") != "1":
        pytest.skip("Opt-in previously acquired Connaught Place snapshot")
    settings, sessions = guarded
    async with sessions() as db:
        data = await db.scalar(
            select(GeoDataset.manifest).where(
                GeoDataset.study_slug == "connaught-place", GeoDataset.active
            )
        )
    assert data and data["source"].startswith("overpass_")
    assert (
        data["stats"]["node_count"] > 0
        and data["stats"]["enriched_edges"] == data["stats"]["edge_count"]
    )
    assert data["stats"]["feature_categories"]["building"] > 0
    async with client_for(create_app(settings)) as client:
        prefix = PREFIX
        point = {"latitude": 28.6328, "longitude": 77.2197, "study_area_id": "connaught-place"}
        start = perf_counter()
        nearest = await client.get(
            prefix + "/network/nearest", params=point | {"radius_m": 150, "limit": 3}
        )
        print(
            f"Live nearest API, cold session including network latency: {perf_counter() - start:.3f} s"
        )
        assert nearest.status_code == 200
        context = await client.get(
            prefix + "/network/edges/" + nearest.json()["matches"][0]["id"] + "/features"
        )
        assert context.status_code == 200 and context.json()["contexts"]
        assert (await client.get(prefix + "/coverage", params=point)).json()["covered"]
        assert (
            await client.get(
                prefix + "/network/nearest", params=point | {"latitude": 0, "longitude": 0}
            )
        ).status_code == 404
        viewport = dict(zip(("west", "south", "east", "north"), BBOX, strict=True))
        result = await client.get(
            prefix + "/features", params=viewport | {"study_area_id": "connaught-place", "limit": 5}
        )
        assert result.status_code == 200 and len(result.json()["features"]) == 5
