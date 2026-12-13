from itertools import batched
from uuid import UUID

from geoalchemy2 import WKBElement
from sqlalchemy import func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.geospatial import GeoDataset, PedestrianEdge
from app.models.risk import RiskGridCell, RiskSnapshot, RoadExposure
from app.schemas.environment import parse_time


async def geospatial_input(db: AsyncSession, slug: str, version: str | None) -> dict | None:
    condition = GeoDataset.id == version if version else GeoDataset.active
    row = (
        (
            await db.execute(
                select(
                    GeoDataset.manifest, func.ST_AsBinary(GeoDataset.boundary).label("boundary_wkb")
                ).where(GeoDataset.study_slug == slug, condition)
            )
        )
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else None


async def graph_edges(db: AsyncSession, version: str) -> list[dict]:
    rows = await db.execute(
        select(
            PedestrianEdge.id,
            PedestrianEdge.length_m,
            PedestrianEdge.context,
            func.ST_AsBinary(PedestrianEdge.geom).label("wkb"),
        )
        .where(PedestrianEdge.dataset_id == version)
        .order_by(PedestrianEdge.id)
        .limit(30001)
    )
    result = [dict(item) for item in rows.mappings()]
    if not 1 <= len(result) <= 30000:
        raise ValueError("Graph is empty or exceeds the snapshot edge budget.")
    return result


async def existing_or_claim(db: AsyncSession, dataset: str, snapshot: str) -> dict | None:
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:dataset, 0))"), {"dataset": dataset}
    )
    manifest = await db.scalar(select(RiskSnapshot.manifest).where(RiskSnapshot.id == snapshot))
    if manifest:
        return manifest
    count = await db.scalar(
        select(func.count()).select_from(RiskSnapshot).where(RiskSnapshot.dataset_id == dataset)
    )
    if count >= 64:
        raise ValueError("The graph has reached its 64-snapshot research budget.")
    return None


async def persist_snapshot(
    db: AsyncSession, manifest: dict, roads: list[dict], grid: list[dict]
) -> None:
    identifier = manifest["id"]
    dataset_id = manifest["dataset_id"]
    await db.execute(
        insert(RiskSnapshot).values(
            id=identifier,
            dataset_id=dataset_id,
            mode=manifest["mode"],
            requested_at=parse_time(manifest["requested_at"]),
            generated_at=parse_time(manifest["generated_at"]),
            grid_size_m=manifest["grid_size_m"],
            manifest=manifest,
        )
    )
    for group in batched(roads, 750):
        await db.execute(
            insert(RoadExposure),
            [
                {
                    "snapshot_id": identifier,
                    "dataset_id": dataset_id,
                    "edge_id": row["edge_id"],
                    "score": row["score"],
                    "details": row["details"],
                }
                for row in group
            ],
        )
    for group in batched(grid, 500):
        await db.execute(
            insert(RiskGridCell),
            [
                {
                    "snapshot_id": identifier,
                    "cell_id": row["cell_id"],
                    "score": row["score"],
                    "area_m2": row["area_m2"],
                    "details": row["details"],
                    "geom": WKBElement(row["geometry"].wkb, srid=4326),
                }
                for row in group
            ],
        )


async def export_records(db: AsyncSession, identifier: str):
    roads = await db.execute(
        select(
            RoadExposure.edge_id,
            RoadExposure.score,
            RoadExposure.details,
            PedestrianEdge.length_m,
            func.ST_AsBinary(PedestrianEdge.geom).label("wkb"),
        )
        .join(PedestrianEdge, PedestrianEdge.id == RoadExposure.edge_id)
        .where(RoadExposure.snapshot_id == identifier)
        .order_by(RoadExposure.edge_id)
        .limit(30001)
    )
    grid = await db.execute(
        select(
            RiskGridCell.cell_id,
            RiskGridCell.score,
            RiskGridCell.details,
            RiskGridCell.area_m2,
            func.ST_AsBinary(RiskGridCell.geom).label("wkb"),
        )
        .where(RiskGridCell.snapshot_id == identifier)
        .order_by(RiskGridCell.cell_id)
        .limit(5001)
    )
    return [dict(row) for row in roads.mappings()], [dict(row) for row in grid.mappings()]


async def directed_exposure(
    db: AsyncSession,
    *,
    study_area_id: str,
    dataset_id: str,
    snapshot_id: str,
    edge_ids: list[UUID],
    requested_at=None,
) -> list[dict]:
    """Bounded, version-scoped inputs for a future routing service."""
    if not 1 <= len(edge_ids) <= 500:
        raise ValueError("Specify 1-500 directed edges.")
    query = (
        select(
            RoadExposure.edge_id,
            RoadExposure.score,
            RoadExposure.details,
            PedestrianEdge.length_m,
            PedestrianEdge.context,
            RiskSnapshot.manifest,
        )
        .join(PedestrianEdge, RoadExposure.edge_id == PedestrianEdge.id)
        .join(RiskSnapshot, RoadExposure.snapshot_id == RiskSnapshot.id)
        .join(GeoDataset, GeoDataset.id == RiskSnapshot.dataset_id)
        .where(
            RoadExposure.snapshot_id == snapshot_id,
            RoadExposure.dataset_id == dataset_id,
            GeoDataset.study_slug == study_area_id,
            RoadExposure.edge_id.in_(edge_ids),
        )
        .order_by(RoadExposure.edge_id)
    )
    if requested_at is not None:
        query = query.where(RiskSnapshot.requested_at == requested_at)
    rows = (await db.execute(query)).mappings()
    return [dict(row) for row in rows]


async def snapshot_edge_scores(db: AsyncSession, dataset_id: str, snapshot_id: str):
    """Compact study-wide retrieval for the routing cache."""
    rows = await db.execute(
        select(RoadExposure.edge_id, RoadExposure.score)
        .where(RoadExposure.dataset_id == dataset_id, RoadExposure.snapshot_id == snapshot_id)
        .order_by(RoadExposure.edge_id)
        .limit(30001)
    )
    return rows.all()
