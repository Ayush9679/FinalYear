from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.environment import Point

Category = Literal[
    "building",
    "greenery",
    "tree",
    "water",
    "land_use",
    "major_road",
    "pedestrian_zone",
    "rest_facility",
    "transport",
]


class Viewport(BaseModel):
    west: float = Field(ge=-180, le=180, allow_inf_nan=False)
    south: float = Field(ge=-90, le=90, allow_inf_nan=False)
    east: float = Field(ge=-180, le=180, allow_inf_nan=False)
    north: float = Field(ge=-90, le=90, allow_inf_nan=False)

    def bounds(self) -> tuple[float, float, float, float]:
        return self.west, self.south, self.east, self.north


class GeoFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    id: str
    geometry: dict
    properties: dict


class FeaturePage(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[GeoFeature]
    dataset_version: str
    attribution: str
    next_cursor: str | None


class StudySummary(BaseModel):
    slug: str
    name: str
    version: str
    area_km2: float
    bbox: tuple[float, float, float, float]
    source: str
    source_timestamp: datetime | None
    retrieved_at: datetime
    attribution: str
    coverage_status: Literal["mapped_coverage", "incomplete"]
    stats: dict
    outdated: bool


class StudyDetails(StudySummary):
    boundary: dict
    settings: dict


class StudyPage(BaseModel):
    study_areas: list[StudySummary]
    next_cursor: str | None


class Coverage(BaseModel):
    covered: bool
    study_area: StudySummary | None


class NearbyNode(BaseModel):
    osm_id: int
    geometry: dict
    distance_m: float


class EdgeMatch(BaseModel):
    id: UUID
    from_osm: int
    to_osm: int
    way_ids: list[int]
    length_m: float
    distance_m: float
    snapped: dict
    geometry: dict
    closest_endpoint: NearbyNode


class NearestEdges(BaseModel):
    requested: Point
    dataset_version: str
    attribution: str
    matches: list[EdgeMatch]


class EdgeContext(BaseModel):
    id: UUID
    dataset_version: str
    contexts: dict[str, dict]
    sidewalk: str | None
    surface: str | None
    extraction: dict
    attribution: str
