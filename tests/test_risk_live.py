import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from shapely.geometry import MultiPolygon, box
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import make_engine
from app.main import create_app
from app.models.geospatial import GeoDataset, PedestrianEdge
from app.models.risk import RiskGridCell, RiskSnapshot, RoadExposure
from app.repositories.risk import directed_exposure, existing_or_claim, persist_snapshot

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.getenv("ECONAV_LIVE_DB_TESTS") != "1", reason="Opt-in isolated database"),
]
STUDY = "connaught-place"
BASE = "/api/v1/environment"
VIEWPORT = {
    "west": 77.213,
    "south": 28.6275,
    "east": 77.2265,
    "north": 28.6395,
    "study_area_id": STUDY,
}


@pytest.fixture
async def risk_db():
    settings = get_settings().model_copy(update={"ENVIRONMENT": "testing"})
    engine = make_engine(settings, settings.migration_database_url())
    try:
        yield settings, async_sessionmaker(engine)
    finally:
        await engine.dispose()


async def test_risk_schema_constraints_and_rollback(risk_db):
    _, sessions = risk_db
    identifier = uuid4().hex * 2
    now = datetime.now(UTC)
    async with sessions() as db:
        try:
            dataset = await db.scalar(
                select(GeoDataset.id).where(GeoDataset.study_slug == STUDY, GeoDataset.active)
            )
            edge = await db.scalar(
                select(PedestrianEdge.id).where(PedestrianEdge.dataset_id == dataset).limit(1)
            )
            manifest = {
                "id": identifier,
                "dataset_id": dataset,
                "mode": "historical",
                "grid_size_m": 100,
                "requested_at": now.isoformat(),
                "generated_at": now.isoformat(),
            }
            row = {"edge_id": edge, "score": 16, "details": {}}
            cell = {
                "cell_id": "10:20",
                "geometry": MultiPolygon([box(77.213, 28.63, 77.214, 28.631)]),
                "area_m2": 1000,
                "score": 16,
                "details": {},
            }
            with pytest.raises(IntegrityError):
                async with db.begin_nested():
                    await persist_snapshot(db, manifest, [row | {"edge_id": uuid4()}], [cell])
            with pytest.raises(IntegrityError):
                async with db.begin_nested():
                    await persist_snapshot(db, manifest, [row], [cell | {"score": 101}])
            assert await db.get(RiskSnapshot, identifier) is None
            assert await existing_or_claim(db, dataset, identifier) is None
            await persist_snapshot(db, manifest, [row], [cell])
            assert (await existing_or_claim(db, dataset, identifier))["id"] == identifier
            assert (
                await db.scalar(
                    select(func.count())
                    .select_from(RiskGridCell)
                    .where(RiskGridCell.snapshot_id == identifier)
                )
                == 1
            )
            inputs = await directed_exposure(
                db,
                study_area_id=STUDY,
                dataset_id=dataset,
                snapshot_id=identifier,
                edge_ids=[edge],
                requested_at=now,
            )
            assert len(inputs) == 1 and inputs[0]["score"] == 16
            assert not await directed_exposure(
                db,
                study_area_id="wrong",
                dataset_id=dataset,
                snapshot_id=identifier,
                edge_ids=[edge],
            )
        finally:
            await db.rollback()
    async with sessions() as db:
        assert await db.get(RiskSnapshot, identifier) is None
        assert (
            await db.scalar(
                text("SELECT count(*) FROM pg_indexes WHERE indexname='ix_risk_grid_geom'")
            )
            == 1
        )


async def test_live_connaught_place_risk_endpoints(risk_db, client_for):
    if os.getenv("ECONAV_LIVE_RISK_TESTS") != "1":
        pytest.skip("Opt-in verified development risk snapshots")
    settings, sessions = risk_db
    async with sessions() as db:
        history = await db.scalar(
            select(RiskSnapshot.manifest)
            .join(GeoDataset, GeoDataset.id == RiskSnapshot.dataset_id)
            .where(
                GeoDataset.study_slug == STUDY,
                RiskSnapshot.mode == "historical",
                RiskSnapshot.grid_size_m == 100,
            )
            .order_by(RiskSnapshot.requested_at.desc())
            .limit(1)
        )
        forecasts = (
            await db.scalars(
                select(RiskSnapshot.manifest)
                .join(GeoDataset, GeoDataset.id == RiskSnapshot.dataset_id)
                .where(
                    GeoDataset.study_slug == STUDY,
                    RiskSnapshot.mode == "forecast",
                    RiskSnapshot.grid_size_m == 100,
                )
                .order_by(RiskSnapshot.requested_at.desc())
                .limit(10)
            )
        ).all()
        assert history and len({item["requested_at"] for item in forecasts}) >= 2
        forecast = forecasts[0]
        assert forecast["sources"]["air_quality"]["source"]["spatial_resolution_m"] == 45000
        assert forecast["summary"]["directed_edges"] == 6236
        assert history["summary"]["valid_scores"] > 0
        assert history["summary"]["grid_cells"] > 0
        actual = await db.scalar(
            select(func.count())
            .select_from(RoadExposure)
            .where(RoadExposure.snapshot_id == forecast["id"])
        )
        assert actual == forecast["summary"]["directed_edges"]
    async with client_for(create_app(settings)) as client:
        assert (
            await client.get(BASE + "/layers", params={"study_area_id": STUDY})
        ).status_code == 200
        assert (
            await client.get(BASE + "/risk-snapshots", params={"study_area_id": STUDY})
        ).status_code == 200
        result = await client.get(BASE + "/risk-snapshots/" + history["id"])
        assert result.status_code == 200 and result.json()["snapshot_freshness"] == "historical"
        params = VIEWPORT | {"snapshot_id": history["id"], "limit": 2, "grid_size_m": 100}
        page = await client.get(BASE + "/heatmap", params=params)
        assert page.status_code == 200 and page.json()["next_cursor"]
        assert page.json()["type"] == "FeatureCollection"
        cursor = page.json()["next_cursor"]
        next_page = await client.get(BASE + "/heatmap", params=params | {"cursor": cursor})
        assert next_page.status_code == 200
        assert {feature["id"] for feature in page.json()["features"]}.isdisjoint(
            feature["id"] for feature in next_page.json()["features"]
        )
        outside = await client.get(BASE + "/heatmap", params=params | {"west": 80, "east": 80.005})
        assert outside.status_code == 404
        roads = await client.get(
            BASE + "/road-exposure", params=VIEWPORT | {"snapshot_id": history["id"], "limit": 2}
        )
        assert roads.status_code == 200 and roads.json()["features"]
        edge = roads.json()["features"][0]["id"]
        detail = await client.get(
            BASE + "/road-exposure/" + edge,
            params={"study_area_id": STUDY, "snapshot_id": history["id"]},
        )
        assert detail.status_code == 200 and detail.json()["feature"]["properties"]["components"]
        pollution = await client.get(
            BASE + "/pollution-map",
            params=VIEWPORT
            | {
                "snapshot_id": forecast["id"],
                "layer": "pm2_5",
                "limit": 3,
            },
        )
        assert pollution.status_code == 200
        assert pollution.json()["background"]["pollution_source_resolution_m"] == 45000
        values = {item["properties"]["value"] for item in pollution.json()["features"]}
        assert values == {forecast["sources"]["air_quality"]["parameters"]["pm2_5"]["value"]}
