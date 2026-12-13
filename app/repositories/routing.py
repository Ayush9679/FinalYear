from datetime import UTC, datetime

from sqlalchemy import select, text

from app.core.exceptions import AppError
from app.models.geospatial import GeoDataset
from app.models.risk import RiskSnapshot
from app.repositories.geospatial import NEARBY_EDGES_SQL
from app.repositories.risk import snapshot_edge_scores
from app.services.risk.background import value

POINT_SQL = "ST_SetSRID(ST_MakePoint(:longitude,:latitude),4326)"


async def dataset(db, slug, version):
    row = await db.scalar(
        select(GeoDataset.manifest).where(
            GeoDataset.study_slug == slug,
            GeoDataset.id == version if version else GeoDataset.active,
        )
    )
    if row is None:
        raise AppError(404, "ROUTING_STUDY_UNAVAILABLE", "No matching pedestrian dataset.")
    return row


async def cover(db, version, point, label):
    result = await db.scalar(
        text(f"""
        SELECT ST_Covers(boundary,{POINT_SQL}) FROM geospatial_datasets WHERE id=:version
    """),
        point.model_dump() | {"version": version},
    )
    if not result:
        raise AppError(
            404, f"{label.upper()}_OUTSIDE_COVERAGE", f"{label.title()} is outside study coverage."
        )


async def nearest_candidates(db, version, point, radius, limit=12):
    result = await db.execute(
        text(f"""
        {NEARBY_EDGES_SQL}
        SELECT id, distance_m FROM nearby ORDER BY distance_m,id
    """),
        point.model_dump() | {"version": version, "radius": radius, "limit": limit},
    )
    return result.mappings().all()


async def load_rows(db, version):
    result = await db.execute(
        text("""
        SELECT id,from_osm,to_osm,edge_key,way_ids,length_m,tags,
               context->'50' AS context,ST_AsBinary(geom) AS geometry
        FROM pedestrian_edges WHERE dataset_id=:version ORDER BY id LIMIT 30001
    """),
        {"version": version},
    )
    rows = result.mappings().all()
    if not 1 <= len(rows) <= 30000:
        raise AppError(
            503, "GRAPH_SIZE_LIMIT", "Pedestrian graph is empty or exceeds routing limits."
        )
    return rows


async def snapshot(db, version, identifier, at, age):
    now = datetime.now(UTC)
    query = select(RiskSnapshot.manifest).where(RiskSnapshot.dataset_id == version)
    if identifier:
        query = query.where(RiskSnapshot.id == identifier)
    elif at is not None:
        query = query.where(RiskSnapshot.requested_at == at)
    else:
        query = query.where(
            RiskSnapshot.mode.in_(("current", "forecast")), RiskSnapshot.requested_at <= now
        )
    row = await db.scalar(
        query.order_by(
            RiskSnapshot.requested_at.desc(), RiskSnapshot.generated_at.desc(), RiskSnapshot.id
        ).limit(1)
    )
    if row is None:
        if identifier or at is not None:
            raise AppError(
                404,
                "RISK_SNAPSHOT_MISMATCH",
                "No matching snapshot belongs to this pedestrian dataset.",
            )
        return None
    stale = (
        row["mode"] != "historical"
        and max(
            (now - datetime.fromisoformat(row[name])).total_seconds()
            for name in ("requested_at", "generated_at")
        )
        > age
    )
    return row | {"routing_stale": stale}


async def exposures(db, manifest, edges):
    rows = await snapshot_edge_scores(db, manifest["dataset_id"], manifest["id"])
    if len(rows) > 30000:
        raise AppError(503, "EXPOSURE_SIZE_LIMIT", "Snapshot exceeds routing limits.")
    pollution = manifest["sources"]["air_quality"]
    pm25, pm10 = value(pollution, "pm2_5"), value(pollution, "pm10")
    pm25 = pm25 if pm25 is not None and pm25 >= 0 else None
    pm10 = pm10 if pm10 is not None and pm10 >= 0 else None
    return {edge: (score, pm25, pm10) for edge, score in rows if edge in edges}
