from itertools import batched
from uuid import NAMESPACE_URL, uuid5

from geoalchemy2 import WKBElement
from sqlalchemy import insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.geospatial import GeoDataset, GeoObject, PedestrianEdge, PedestrianNode, StudyArea


def edge_id(version: str, row: dict):
    return uuid5(
        NAMESPACE_URL, f"econav:{version}:edge:{row['from_osm']}:{row['to_osm']}:{row['edge_key']}"
    )


def feature_id(version: str, row: dict):
    return uuid5(NAMESPACE_URL, f"econav:{version}:{row['object_type']}:{row['osm_id']}")


def spatial(row, version):
    return {key: value for key, value in row.items() if key != "geometry"} | {
        "dataset_id": version,
        "geom": WKBElement(row["geometry"].wkb, srid=4326),
    }


async def persist(db: AsyncSession, snapshot, *, activate: bool) -> bool:
    manifest = snapshot.manifest
    slug, version = manifest["slug"], manifest["version"]
    await db.execute(
        pg_insert(StudyArea)
        .values(slug=slug, name=manifest["name"])
        .on_conflict_do_nothing(index_elements=[StudyArea.slug])
    )
    await db.execute(select(StudyArea.slug).where(StudyArea.slug == slug).with_for_update())
    exists = await db.scalar(select(GeoDataset.id).where(GeoDataset.id == version))
    if not exists:
        await db.execute(
            insert(GeoDataset).values(
                id=version,
                study_slug=slug,
                boundary=WKBElement(snapshot.boundary.wkb, srid=4326),
                active=False,
                manifest=manifest,
            )
        )
        for model, records, identifier in (
            (PedestrianNode, snapshot.nodes, None),
            (PedestrianEdge, snapshot.edges, edge_id),
            (GeoObject, snapshot.features, feature_id),
        ):
            for batch in batched(records, 250):
                rows = [
                    spatial(row, version) | ({"id": identifier(version, row)} if identifier else {})
                    for row in batch
                ]
                await db.execute(insert(model), rows)
    if activate:
        await db.execute(
            update(GeoDataset)
            .where(GeoDataset.study_slug == slug, GeoDataset.active, GeoDataset.id != version)
            .values(active=False)
        )
        await db.execute(update(GeoDataset).where(GeoDataset.id == version).values(active=True))
    return not exists


NEARBY_EDGES_SQL = """
    WITH p AS (SELECT CAST(ST_SetSRID(ST_MakePoint(:longitude,:latitude),4326) AS geography) AS g),
    nearby AS (
        SELECT id, from_osm, to_osm, way_ids, length_m, geom, p.g,
               ST_Distance(CAST(geom AS geography),p.g) AS distance_m
        FROM pedestrian_edges CROSS JOIN p
        WHERE dataset_id=:version AND ST_DWithin(CAST(geom AS geography),p.g,:radius)
        ORDER BY distance_m, id LIMIT :limit
    )
"""
