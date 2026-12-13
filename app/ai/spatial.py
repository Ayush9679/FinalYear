from math import isfinite

import numpy as np
from sqlalchemy import text

from app.ai.dataset import ExtraFeature
from app.schemas.environment import Point


async def station_context(db, dataset: str, point: Point, radius: float = 100) -> dict:
    if not 10 <= radius <= 250:
        raise ValueError("Station buffer outside the supported range.")
    row = (
        (
            await db.execute(
                text("""
        WITH station AS (
          SELECT ST_Buffer(ST_SetSRID(ST_MakePoint(:lon,:lat),4326)::geography,:radius)::geometry AS geom
        ), coverage AS (
          SELECT ST_Covers(d.boundary,s.geom) AS complete,s.geom,d.manifest
          FROM geospatial_datasets d CROSS JOIN station s WHERE d.id=:dataset
        )
        SELECT c.complete,c.manifest,
          CASE WHEN c.complete THEN (SELECT count(*) FROM geospatial_features f WHERE f.dataset_id=:dataset
            AND f.categories @> '["tree"]'::jsonb AND ST_Intersects(c.geom,f.geom)) END AS mapped_tree_count,
          CASE WHEN c.complete THEN (SELECT COALESCE(ST_Area(ST_UnaryUnion(ST_Collect(
             ST_Intersection(c.geom,f.geom)))::geography),0) / ST_Area(c.geom::geography)
             FROM geospatial_features f WHERE f.dataset_id=:dataset
               AND f.categories @> '["greenery"]'::jsonb AND ST_Intersects(c.geom,f.geom)) END AS mapped_green_fraction
        FROM coverage c
    """),
                {
                    "dataset": dataset,
                    "lon": point.longitude,
                    "lat": point.latitude,
                    "radius": radius,
                },
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return {}
    manifest = row["manifest"]
    return {
        name: ExtraFeature(
            value=row[name],
            available_at=manifest["retrieved_at"],
            source="OpenStreetMap mapped context",
            group=dataset,
            provenance={"radius_m": radius, "complete_buffer": row["complete"]},
        )
        for name in ("mapped_tree_count", "mapped_green_fraction")
    }


def ndvi(red, nir, scl, *, red_scale, red_offset, nir_scale, nir_offset):
    red_raw, nir_raw, scl = np.asarray(red), np.asarray(nir), np.asarray(scl)
    if not (red_raw.shape == nir_raw.shape == scl.shape) or not all(
        isfinite(v) for v in (red_scale, red_offset, nir_scale, nir_offset)
    ):
        raise ValueError("Invalid raster alignment or scaling.")
    red = red_raw * red_scale + red_offset
    nir = nir_raw * nir_scale + nir_offset
    denominator = nir + red
    valid = (red_raw > 0) & (nir_raw > 0) & np.isin(scl, [4, 5, 6, 7])
    valid &= np.isfinite(denominator) & (red >= 0) & (nir >= 0) & (denominator > 0)
    return np.divide(nir - red, denominator, out=np.full(red.shape, np.nan), where=valid)


def landsat_temperature(dn, qa):
    """Collection 2 ST with conservative fill/cloud/cirrus/shadow/snow mask."""
    dn, qa = np.asarray(dn), np.asarray(qa, dtype=np.uint16)
    if dn.shape != qa.shape:
        raise ValueError("Raster alignment mismatch.")
    valid = (dn > 0) & np.isfinite(dn) & ((qa & 63) == 0)
    return np.where(valid, dn * 0.00341802 + 149 - 273.15, np.nan)
