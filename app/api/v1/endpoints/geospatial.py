from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request
from pyproj import Geod
from sqlalchemy import text

from app.api.dependencies.auth import Database
from app.core.exceptions import AppError, error_docs
from app.repositories.geospatial import NEARBY_EDGES_SQL
from app.schemas.environment import Point
from app.schemas.geospatial import (
    Category,
    Coverage,
    EdgeContext,
    FeaturePage,
    GeoFeature,
    NearestEdges,
    StudyDetails,
    StudyPage,
    Viewport,
)

WGS84 = Geod(ellps="WGS84")


async def limit_geo(request: Request) -> None:
    if not request.app.state.settings.GEOSPATIAL_ENABLED:
        raise AppError(503, "GEOSPATIAL_DISABLED", "Geospatial services are disabled.")
    await request.app.state.geo_limits.check(request, "geospatial", 30)


router = APIRouter(
    prefix="/geospatial",
    tags=["geospatial"],
    dependencies=[Depends(limit_geo)],
    responses=error_docs(404, 422, 429, 503),
)
Coords = Annotated[Point, Query()]
Bounds = Annotated[Viewport, Query()]
Study = Annotated[str, Query(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
Slug = Annotated[str, Path(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
Limit = Annotated[int, Query(ge=1, le=250)]
POINT_SQL = "ST_SetSRID(ST_MakePoint(:longitude, :latitude), 4326)"
BOX_SQL = "ST_MakeEnvelope(:west,:south,:east,:north,4326)"


def missing(code="STUDY_AREA_UNAVAILABLE", message="No active study-area coverage was found."):
    return AppError(404, code, message)


def summary(manifest: dict) -> dict:
    stamp = datetime.fromisoformat(manifest["source_timestamp"] or manifest["retrieved_at"])
    return {
        key: manifest[key]
        for key in (
            "slug",
            "name",
            "version",
            "area_km2",
            "bbox",
            "source",
            "source_timestamp",
            "retrieved_at",
            "attribution",
            "coverage_status",
            "stats",
        )
    } | {"outdated": datetime.now(UTC) - stamp > timedelta(days=90)}


async def covered(db, point: Point, slug: str | None = None):
    return await db.scalar(
        text(f"""
        SELECT manifest FROM geospatial_datasets
        WHERE active AND ST_Covers(boundary, {POINT_SQL})
          AND (CAST(:slug AS text) IS NULL OR study_slug = :slug)
        ORDER BY study_slug LIMIT 1
        """),
        point.model_dump() | {"slug": slug},
    )


@router.get("/study-areas", response_model=StudyPage)
async def study_areas(db: Database, limit: Limit = 25, after: Study | None = None):
    manifests = await db.scalars(
        text("""
        SELECT manifest FROM geospatial_datasets
        WHERE active AND (CAST(:after AS text) IS NULL OR study_slug > :after)
        ORDER BY study_slug LIMIT :limit
        """),
        {"limit": min(limit, 50) + 1, "after": after},
    )
    rows = list(manifests)
    page = rows[: min(limit, 50)]
    cursor = page[-1]["slug"] if len(rows) > len(page) else None
    return {"study_areas": [summary(item) for item in page], "next_cursor": cursor}


@router.get("/study-areas/{study_area_id}", response_model=StudyDetails)
async def study_area(db: Database, study_area_id: Slug):
    row = await db.scalar(
        text("SELECT manifest FROM geospatial_datasets WHERE active AND study_slug=:slug"),
        {"slug": study_area_id},
    )
    if row is None:
        raise missing()
    return summary(row) | {"boundary": row["boundary"], "settings": row["settings"]}


@router.get("/coverage", response_model=Coverage)
async def coverage(db: Database, point: Coords, study_area_id: Study | None = None):
    row = await covered(db, point, study_area_id)
    return {"covered": row is not None, "study_area": summary(row) if row is not None else None}


@router.get("/network/nearest", response_model=NearestEdges)
async def nearest(
    request: Request,
    db: Database,
    point: Coords,
    study_area_id: Study | None = None,
    radius_m: Annotated[float, Query(gt=0, le=500, allow_inf_nan=False)] = 50,
    limit: Annotated[int, Query(ge=1, le=5)] = 1,
):
    if radius_m > request.app.state.settings.GEOSPATIAL_MAX_SNAP_DISTANCE_METERS:
        raise AppError(422, "SNAP_RADIUS_LIMIT", "The search radius exceeds the configured limit.")
    data = await covered(db, point, study_area_id)
    if data is None:
        raise missing()
    results = await db.execute(
        text(f"""
        {NEARBY_EDGES_SQL}
        SELECT nearby.id, from_osm, to_osm, way_ids, length_m, nearby.distance_m,
               CAST(ST_AsGeoJSON(ST_ClosestPoint(CAST(nearby.geom AS geography), g)) AS jsonb) AS snapped,
               CAST(ST_AsGeoJSON(nearby.geom) AS jsonb) AS geometry,
               jsonb_build_object('osm_id', endpoint.osm_id, 'distance_m', endpoint.distance_m,
                   'geometry', CAST(ST_AsGeoJSON(endpoint.geom) AS jsonb)) AS closest_endpoint
        FROM nearby CROSS JOIN LATERAL (
            SELECT osm_id, geom, ST_Distance(CAST(geom AS geography), nearby.g) AS distance_m
            FROM pedestrian_nodes
            WHERE dataset_id=:version AND osm_id IN (nearby.from_osm, nearby.to_osm)
            ORDER BY distance_m, osm_id LIMIT 1
        ) AS endpoint
        ORDER BY nearby.distance_m, nearby.id
        """),
        point.model_dump() | {"version": data["version"], "radius": radius_m, "limit": limit},
    )
    matches = [dict(row) for row in results.mappings()]
    if not matches:
        raise missing(
            "NO_EDGE_WITHIN_RADIUS", "No eligible mapped edge was found within the search radius."
        )
    return {
        "requested": point,
        "dataset_version": data["version"],
        "attribution": data["attribution"],
        "matches": matches,
    }


def validate_viewport(bounds: Viewport, maximum: float):
    west, south, east, north = bounds.bounds()
    if not (0 < east - west <= 0.2 and 0 < north - south <= 0.2):
        raise AppError(422, "VIEWPORT_LIMIT", "Invalid viewport or viewport too large.")
    signed, _ = WGS84.polygon_area_perimeter([west, east, east, west], [south, south, north, north])
    if not 0 < abs(signed) <= maximum * 1e6:
        raise AppError(422, "VIEWPORT_LIMIT", "Invalid viewport or viewport too large.")


async def viewport_page(
    request: Request,
    db: Database,
    bounds: Viewport,
    slug: str,
    limit: int,
    cursor: UUID | None,
    category: Category | None,
    *,
    objects: bool,
) -> FeaturePage:
    cfg = request.app.state.settings
    validate_viewport(bounds, cfg.GEOSPATIAL_MAX_VIEWPORT_AREA_KM2)
    if limit > cfg.GEOSPATIAL_MAX_FEATURE_RESULTS:
        raise AppError(422, "RESULT_LIMIT", "The result limit exceeds the configured maximum.")
    data = await db.scalar(
        text(f"""
        SELECT manifest FROM geospatial_datasets
        WHERE active AND study_slug=:slug AND ST_Intersects(boundary,{BOX_SQL})
        """),
        bounds.model_dump() | {"slug": slug},
    )
    if data is None:
        raise missing()
    table = "geospatial_features" if objects else "pedestrian_edges"
    columns = (
        "object_type, osm_id, categories, quality_flags"
        if objects
        else "from_osm, to_osm, edge_key, way_ids, length_m"
    )
    category_filter = (
        "AND (CAST(:category AS text) IS NULL OR categories @> jsonb_build_array(CAST(:category AS text)))"
        if objects
        else ""
    )
    params = bounds.model_dump() | {
        "version": data["version"],
        "cursor": cursor,
        "limit": limit + 1,
    }
    if objects:
        params["category"] = category
    # Every interpolated SQL fragment is selected from fixed internal constants.
    rows = await db.execute(
        text(f"""
        SELECT id, {columns},
            (ST_NPoints(geom) > 500) AS display_simplified,
            CAST(ST_AsGeoJSON(
                CASE WHEN ST_NPoints(geom) > 500 THEN ST_SimplifyPreserveTopology(geom, 0.00001)
                ELSE geom END
            ) AS jsonb) AS geometry,
            jsonb_strip_nulls(jsonb_build_object(
                'name',tags->'name','highway',tags->'highway','surface',tags->'surface',
                'sidewalk',tags->'sidewalk','foot',tags->'foot','lit',tags->'lit','bridge',tags->'bridge',
                'tunnel',tags->'tunnel','layer',tags->'layer','wheelchair',tags->'wheelchair',
                'crossing',tags->'crossing','building',tags->'building','height',tags->'height',
                'building:levels',tags->'building:levels','landuse',tags->'landuse','amenity',tags->'amenity'
            )) AS osm_tags
        FROM {table}
        WHERE dataset_id=:version AND (CAST(:cursor AS uuid) IS NULL OR id > :cursor)
            AND ST_Intersects(geom,{BOX_SQL}) {category_filter}
        ORDER BY id LIMIT :limit
        """),
        params,
    )
    candidates = list(rows.mappings())
    items = []
    for result in candidates[:limit]:
        properties = dict(result)
        key, geometry = properties.pop("id"), properties.pop("geometry")
        items.append(GeoFeature(id=str(key), geometry=geometry, properties=properties))
    return FeaturePage(
        features=items,
        dataset_version=data["version"],
        attribution=data["attribution"],
        next_cursor=items[-1].id if len(candidates) > limit else None,
    )


@router.get("/network/edges")
async def edges(
    request: Request,
    db: Database,
    bounds: Bounds,
    study_area_id: Study,
    limit: Limit = 50,
    cursor: UUID | None = None,
) -> FeaturePage:
    return await viewport_page(
        request, db, bounds, study_area_id, limit, cursor, None, objects=False
    )


@router.get("/features")
async def features(
    request: Request,
    db: Database,
    bounds: Bounds,
    study_area_id: Study,
    limit: Limit = 50,
    cursor: UUID | None = None,
    category: Category | None = None,
) -> FeaturePage:
    return await viewport_page(
        request, db, bounds, study_area_id, limit, cursor, category, objects=True
    )


@router.get("/network/edges/{edge_id}/features", response_model=EdgeContext)
async def edge_context(db: Database, edge_id: UUID):
    rows = await db.execute(
        text("""
        SELECT e.id, e.dataset_id AS dataset_version, e.context AS contexts,
               e.tags->'sidewalk' AS sidewalk, e.tags->'surface' AS surface,
               d.manifest->'settings' AS extraction, d.manifest->>'attribution' AS attribution
        FROM pedestrian_edges e JOIN geospatial_datasets d ON e.dataset_id=d.id
        WHERE e.id=:edge_id
        """),
        {"edge_id": edge_id},
    )
    row = rows.mappings().first()
    if row is None:
        raise missing("EDGE_NOT_FOUND", "Pedestrian edge not found.")
    return dict(row)
