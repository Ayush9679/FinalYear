from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
from importlib.metadata import version

from shapely import normalize, transform

from app.services.geospatial import projector
from app.services.risk.background import digest, value
from app.services.risk.grid import aggregate, make_grid
from app.services.risk.scoring import (
    ALGORITHM,
    NORMALIZATION,
    Weights,
    category,
    components,
    derived,
    distribution,
    score,
    sensitivity,
)


def identity(
    dataset: dict, sources: dict, mode: str, requested: datetime, size: int, weights: Weights
):
    return digest(
        {
            "dataset": dataset["version"],
            "mode": mode,
            "requested_at": requested.isoformat(),
            "background": {key: source["fingerprint"] for key, source in sources.items()},
            "grid_size_m": size,
            "weights": weights.model_dump(),
            "algorithm": ALGORITHM,
        }
    )


def build_snapshot(dataset, boundary, edges, sources, mode, requested, size, weights, maximum):
    identifier = identity(dataset, sources, mode, requested, size, weights)
    weather, pollution = sources["weather"], sources["air_quality"]
    heat = derived(weather)
    crs, forward, reverse = projector(boundary)
    cells = make_grid(transform(boundary, forward, interleaved=False), size, maximum)
    physical = {}
    records = []
    parts_by_geometry = {}
    coverage = Counter()
    for edge in sorted(edges, key=lambda edge: edge["id"]):
        canonical = normalize(edge["geometry"])
        key = sha256(canonical.wkb).hexdigest()
        context = edge["context"].get("50")
        if key not in physical:
            parts = components(heat, weather, context)
            exposure, contributions = score(parts, weights)
            parts_by_geometry[key] = parts
            physical[key] = (
                transform(canonical, forward, interleaved=False),
                exposure,
                contributions,
            )
        _, exposure, contributions = physical[key]
        parts = parts_by_geometry[key]
        missing = [name for name, val in parts.items() if val is None]
        pollution_missing = any(value(pollution, key) is None for key in ("pm2_5", "pm10"))
        quality = (
            "complete"
            if not missing and not pollution_missing
            else ("unavailable" if len(missing) == 3 and pollution_missing else "partial")
        )
        coverage[quality] += 1
        records.append(
            {
                "edge_id": edge["id"],
                "score": exposure,
                "geometry": edge["geometry"],
                "length_m": edge["length_m"],
                "details": {
                    "physical_geometry_id": key,
                    "components": parts,
                    "contributions": contributions,
                    "category": category(exposure),
                    "quality": quality,
                    "missing_components": missing,
                    "flags": ["geographic_proxy_only", "shared_background"]
                    + (
                        ["coverage_truncated"]
                        if context and context.get("boundary_truncated")
                        else []
                    )
                    + (["pollution_incomplete"] if pollution_missing else []),
                },
            }
        )
    grid = aggregate(cells, [(line, exposure) for line, exposure, _ in physical.values()], reverse)
    manifest = {
        "id": identifier,
        "study_area_id": dataset["slug"],
        "dataset_id": dataset["version"],
        "boundary": dataset["boundary"],
        "mode": mode,
        "requested_at": requested.isoformat(),
        "generated_at": datetime.now(UTC).isoformat(),
        "grid_size_m": size,
        "metric_crs": crs.to_string(),
        "algorithm_version": ALGORITHM,
        "weights": weights.model_dump(),
        "normalization": NORMALIZATION,
        "context_radius_m": 50,
        "sources": sources,
        "heat_index": heat,
        "attribution": [dataset["attribution"]]
        + [source["source"]["attribution"] for source in sources.values() if "source" in source],
        "warnings": [
            "Grid cells and edges share the provider-scale background. Display spacing does not indicate source accuracy.",
            "EHES is an experimental geographic exposure proxy. It has no clinical interpretation.",
            "The mapped green fraction does not establish measured canopy or shade.",
        ],
        "software": {name: version(name) for name in ("shapely", "pyproj", "sqlalchemy")},
        "summary": {
            "directed_edges": len(records),
            "physical_geometries": len(physical),
            "grid_cells": len(grid),
            "valid_scores": sum(row["score"] is not None for row in records),
            "partial_scores": 0,
            "unavailable_scores": sum(row["score"] is None for row in records),
            "quality": dict(coverage),
            "grid_quality": dict(Counter(cell["details"]["quality"] for cell in grid)),
            "directed_score_distribution": distribution(
                [row["score"] for row in records if row["score"] is not None]
            ),
        },
        "sensitivity": sensitivity(parts_by_geometry, weights),
    }
    return manifest, records, grid
