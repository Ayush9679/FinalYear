from typing import Literal

from pydantic import AwareDatetime, BaseModel

from app.schemas.geospatial import GeoFeature

HeatLayer = Literal["temperature", "heat_index", "ehes", "availability"]
PollutionLayer = Literal[
    "pm2_5",
    "pm10",
    "us_aqi",
    "european_aqi",
    "carbon_monoxide",
    "nitrogen_dioxide",
    "sulphur_dioxide",
    "ozone",
    "dust",
]


class SnapshotInfo(BaseModel):
    id: str
    study_area_id: str
    dataset_id: str
    algorithm_version: str
    requested_at: AwareDatetime
    generated_at: AwareDatetime
    mode: Literal["current", "forecast", "historical"]
    grid_size_m: int
    snapshot_freshness: Literal["fresh", "stale", "historical"]
    attribution: list[str]
    summary: dict


class SnapshotDetails(SnapshotInfo):
    boundary: dict
    weights: dict
    normalization: dict
    sources: dict
    heat_index: dict
    warnings: list[str]
    sensitivity: dict
    software: dict
    metric_crs: str
    context_radius_m: int


class LayerPage(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[GeoFeature]
    next_cursor: str | None
    snapshot: SnapshotInfo
    background: dict
    layer: str
    analytical_grid_does_not_indicate_source_resolution: bool = True


class LayerCatalog(BaseModel):
    algorithm_version: str
    heat_layers: dict
    pollution_layers: dict
    score_legend: dict
    classification: str
    usable_snapshot_available: bool
    snapshot: SnapshotInfo | None
    source_limitations: list[str]


class EdgeDetail(BaseModel):
    feature: GeoFeature
    snapshot: SnapshotDetails
