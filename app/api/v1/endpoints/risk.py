from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import AwareDatetime
from sqlalchemy import select, text

from app.api.dependencies.auth import Database
from app.api.v1.endpoints.environment import limit_environment
from app.api.v1.endpoints.geospatial import Bounds, Study, validate_viewport
from app.core.exceptions import AppError, error_docs
from app.models.geospatial import GeoDataset
from app.models.risk import RiskSnapshot
from app.repositories.risk import directed_exposure
from app.schemas.geospatial import GeoFeature
from app.schemas.risk import (
    EdgeDetail,
    HeatLayer,
    LayerCatalog,
    LayerPage,
    PollutionLayer,
    SnapshotDetails,
    SnapshotInfo,
)
from app.services.risk.presentation import POLLUTANTS, background_properties, exposure_properties
from app.services.risk.scoring import ALGORITHM, LEGEND

HashQuery = Annotated[str, Query(pattern=r"^[a-f0-9]{64}$")]
HashPath = Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")]
Limit = Annotated[int, Query(ge=1, le=250)]
GridSize = Annotated[int, Query(json_schema_extra={"enum": [50, 100, 250]})]
GridCursor = Annotated[str, Query(pattern=r"^-?[0-9]{1,10}:-?[0-9]{1,10}$")]
HEAT_LAYERS = {
    "temperature": {"unit": "°C", "type": "provider_background"},
    "heat_index": {"unit": "°C", "type": "NOAA deterministic derived"},
    "ehes": {"unit": "score/100", "type": "experimental geographic proxy"},
    "availability": {"unit": None, "type": "data_quality"},
}
POLLUTION_LAYERS = {
    name: {
        "unit": "USAQI" if name == "us_aqi" else "EAQI" if name == "european_aqi" else "µg/m³",
        "type": "CAMS modeled background",
        "native_resolution_m": 45000,
    }
    for name in POLLUTANTS
}


async def enabled(request: Request) -> None:
    if not request.app.state.settings.RISK_ENGINE_ENABLED:
        raise AppError(503, "RISK_DISABLED", "Environmental exposure layers are disabled.")


router = APIRouter(
    prefix="/environment",
    tags=["environmental exposure"],
    dependencies=[Depends(enabled), Depends(limit_environment)],
    responses=error_docs(404, 422, 429, 503),
)


def unavailable():
    return AppError(
        404, "RISK_SNAPSHOT_UNAVAILABLE", "No matching environmental snapshot is available."
    )


def snapshot_info(request: Request, manifest: dict) -> SnapshotInfo:
    now = datetime.now(UTC)
    requested = datetime.fromisoformat(manifest["requested_at"])
    generated = datetime.fromisoformat(manifest["generated_at"])
    age = request.app.state.settings.RISK_MAX_SNAPSHOT_AGE_SECONDS
    freshness = (
        "historical"
        if manifest["mode"] == "historical"
        else (
            "stale"
            if max((now - requested).total_seconds(), (now - generated).total_seconds()) > age
            else "fresh"
        )
    )
    return SnapshotInfo.model_validate(manifest | {"snapshot_freshness": freshness})


def has_usable_scores(manifest: dict) -> bool:
    return manifest.get("summary", {}).get("valid_scores", 0) > 0


async def select_manifest(db, slug, identifier=None, at=None, grid_size=None):
    if identifier is not None and at is not None:
        raise AppError(422, "AMBIGUOUS_SNAPSHOT_SELECTION", "Choose a snapshot ID or a timestamp.")
    query = select(RiskSnapshot.manifest).join(GeoDataset, GeoDataset.id == RiskSnapshot.dataset_id)
    if slug is not None:
        query = query.where(GeoDataset.study_slug == slug)
    if identifier is not None:
        query = query.where(RiskSnapshot.id == identifier)
    elif at is not None:
        query = query.where(RiskSnapshot.requested_at == at)
    else:
        query = query.where(
            GeoDataset.active,
            RiskSnapshot.mode.in_(("current", "forecast")),
            RiskSnapshot.requested_at <= datetime.now(UTC),
        )
    if grid_size is not None:
        query = query.where(RiskSnapshot.grid_size_m == grid_size)
    return await db.scalar(
        query.order_by(
            RiskSnapshot.requested_at.desc(), RiskSnapshot.generated_at.desc(), RiskSnapshot.id
        ).limit(1)
    )


@router.get("/layers")
async def layers(
    request: Request, db: Database, study_area_id: Study | None = None
) -> LayerCatalog:
    manifest = await select_manifest(db, study_area_id)
    info = snapshot_info(request, manifest) if manifest else None
    return LayerCatalog(
        algorithm_version=ALGORITHM,
        heat_layers=HEAT_LAYERS,
        pollution_layers=POLLUTION_LAYERS,
        score_legend=LEGEND,
        classification="EHES visualization categories use inclusive upper bounds",
        usable_snapshot_available=(
            info is not None
            and info.snapshot_freshness == "fresh"
            and has_usable_scores(manifest)
        ),
        snapshot=info,
        source_limitations=[
            "Modeled provider-scale background",
            "Grid spacing is not measurement resolution",
            "EHES is an experimental geographic proxy",
        ],
    )


@router.get("/risk-snapshots")
async def snapshots(
    request: Request,
    db: Database,
    study_area_id: Study,
    limit: Limit = 25,
    before: AwareDatetime | None = None,
) -> list[SnapshotInfo]:
    query = select(RiskSnapshot.manifest).join(GeoDataset, GeoDataset.id == RiskSnapshot.dataset_id)
    query = query.where(GeoDataset.study_slug == study_area_id)
    if before is not None:
        query = query.where(RiskSnapshot.generated_at < before)
    rows = await db.scalars(
        query.order_by(RiskSnapshot.generated_at.desc(), RiskSnapshot.id).limit(min(limit, 50))
    )
    return [snapshot_info(request, manifest) for manifest in rows]


@router.get("/risk-snapshots/{snapshot_id}")
async def snapshot(request: Request, db: Database, snapshot_id: HashPath) -> SnapshotDetails:
    manifest = await select_manifest(db, None, snapshot_id)
    if not manifest:
        raise unavailable()
    return SnapshotDetails.model_validate(manifest | snapshot_info(request, manifest).model_dump())


async def spatial_page(
    request: Request,
    db: Database,
    bounds: Bounds,
    slug: str,
    identifier,
    at,
    grid_size,
    limit: int,
    cursor: str | UUID | None,
    layer: str,
    *,
    roads: bool = False,
) -> LayerPage:
    cfg = request.app.state.settings
    validate_viewport(bounds, cfg.GEOSPATIAL_MAX_VIEWPORT_AREA_KM2)
    if grid_size is not None and grid_size not in {50, 100, 250}:
        raise AppError(422, "INVALID_GRID_SIZE", "Grid spacing must be 50, 100 or 250 metres.")
    if limit > cfg.RISK_MAX_FEATURE_RESULTS:
        raise AppError(422, "RESULT_LIMIT", "The result limit exceeds the configured maximum.")
    manifest = await select_manifest(db, slug, identifier, at, grid_size)
    if not manifest:
        raise unavailable()
    params = bounds.model_dump() | {"id": manifest["id"], "cursor": cursor, "limit": limit + 1}
    envelope = "ST_MakeEnvelope(:west,:south,:east,:north,4326)"
    if roads:
        query = f"""
            SELECT e.edge_id AS feature_id,e.score,e.details,p.length_m,
                   CAST(ST_AsGeoJSON(p.geom) AS jsonb) AS geometry
            FROM road_edge_exposures e JOIN pedestrian_edges p ON p.id=e.edge_id
            WHERE e.snapshot_id=:id AND (CAST(:cursor AS uuid) IS NULL OR e.edge_id>:cursor)
                AND ST_Intersects(p.geom,{envelope})
            ORDER BY e.edge_id LIMIT :limit
        """
    else:
        query = f"""
            SELECT cell_id AS feature_id,score,details,area_m2,
                   CAST(ST_AsGeoJSON(ST_ForcePolygonCCW(geom)) AS jsonb) AS geometry
            FROM risk_grid_cells
            WHERE snapshot_id=:id AND (CAST(:cursor AS text) IS NULL OR cell_id>:cursor)
                AND ST_Intersects(geom,{envelope})
            ORDER BY cell_id LIMIT :limit
        """
    rows = (await db.execute(text(query), params)).mappings().all()
    if not rows:
        intersects = await db.scalar(
            text(
                f"""SELECT ST_Intersects(d.boundary,{envelope})
              FROM risk_snapshots s JOIN geospatial_datasets d ON d.id=s.dataset_id
              WHERE s.id=:id"""
            ),
            {key: value for key, value in params.items() if key not in {"limit", "cursor"}},
        )
        if not intersects:
            raise AppError(404, "OUTSIDE_COVERAGE", "The viewport is outside the study area.")
    background = background_properties(manifest)
    items = []
    for row in rows[:limit]:
        props = exposure_properties(manifest, row, include_background=roads)
        if layer in POLLUTANTS:
            parameter = manifest["sources"]["air_quality"].get("parameters", {}).get(layer)
            props = {
                "value": parameter["value"] if parameter else None,
                "data_quality": "unavailable"
                if not parameter or parameter["value"] is None
                else "modeled_background",
            }
        elif not roads:
            props["value"] = {
                "temperature": background["air_temperature_c"],
                "heat_index": background["heat_index_c"],
                "ehes": row["score"],
                "availability": row["details"]["quality"],
            }[layer]
        if roads:
            props.update(edge_id=str(row["feature_id"]), length_m=row["length_m"])
        else:
            props.update(cell_id=row["feature_id"], area_m2=row["area_m2"])
        items.append(
            GeoFeature(id=str(row["feature_id"]), geometry=row["geometry"], properties=props)
        )
    background["sources"] = manifest["sources"]
    return LayerPage(
        features=items,
        next_cursor=items[-1].id if len(rows) > limit else None,
        snapshot=snapshot_info(request, manifest),
        background=background,
        layer=layer,
    )


@router.get("/heatmap")
async def heatmap(
    request: Request,
    db: Database,
    bounds: Bounds,
    study_area_id: Study,
    layer: HeatLayer = "ehes",
    snapshot_id: HashQuery | None = None,
    at: AwareDatetime | None = None,
    grid_size_m: GridSize | None = None,
    limit: Limit = 25,
    cursor: GridCursor | None = None,
) -> LayerPage:
    return await spatial_page(
        request, db, bounds, study_area_id, snapshot_id, at, grid_size_m, limit, cursor, layer
    )


@router.get("/pollution-map")
async def pollution_map(
    request: Request,
    db: Database,
    bounds: Bounds,
    study_area_id: Study,
    layer: PollutionLayer = "pm2_5",
    snapshot_id: HashQuery | None = None,
    at: AwareDatetime | None = None,
    grid_size_m: GridSize | None = None,
    limit: Limit = 25,
    cursor: GridCursor | None = None,
) -> LayerPage:
    return await spatial_page(
        request, db, bounds, study_area_id, snapshot_id, at, grid_size_m, limit, cursor, layer
    )


@router.get("/road-exposure")
async def road_exposure(
    request: Request,
    db: Database,
    bounds: Bounds,
    study_area_id: Study,
    snapshot_id: HashQuery | None = None,
    at: AwareDatetime | None = None,
    limit: Limit = 25,
    cursor: UUID | None = None,
) -> LayerPage:
    return await spatial_page(
        request,
        db,
        bounds,
        study_area_id,
        snapshot_id,
        at,
        None,
        limit,
        cursor,
        "road_exposure",
        roads=True,
    )


@router.get("/road-exposure/{edge_id}")
async def road_detail(
    request: Request,
    db: Database,
    edge_id: UUID,
    study_area_id: Study,
    snapshot_id: HashQuery | None = None,
    at: AwareDatetime | None = None,
) -> EdgeDetail:
    manifest = await select_manifest(db, study_area_id, snapshot_id, at)
    if not manifest:
        raise unavailable()
    rows = await directed_exposure(
        db,
        study_area_id=study_area_id,
        dataset_id=manifest["dataset_id"],
        snapshot_id=manifest["id"],
        edge_ids=[edge_id],
    )
    if not rows:
        raise AppError(
            404, "EDGE_EXPOSURE_NOT_FOUND", "No exposure record matches the directed edge."
        )
    row = rows[0]
    geometry = await db.scalar(
        text("SELECT CAST(ST_AsGeoJSON(geom) AS jsonb) FROM pedestrian_edges WHERE id=:id"),
        {"id": edge_id},
    )
    properties = exposure_properties(manifest, row) | {
        "edge_id": str(edge_id),
        "length_m": row["length_m"],
        "geographic_context": row["context"].get("50"),
    }
    return EdgeDetail(
        feature=GeoFeature(id=str(edge_id), geometry=geometry, properties=properties),
        snapshot=SnapshotDetails.model_validate(
            manifest | snapshot_info(request, manifest).model_dump()
        ),
    )
