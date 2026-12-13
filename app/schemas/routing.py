from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.schemas.environment import Point

Mode = Literal["shortest", "fastest", "heat", "pollution", "balanced", "personalized"]
Fingerprint = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Priority = Annotated[int, Field(ge=0, le=100)]
Fraction = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Preferences(Input):
    heat_priority: Priority | None = None
    pollution_priority: Priority | None = None
    time_priority: Priority | None = None
    uncertainty_priority: Priority | None = None
    walking_speed_kmh: Annotated[float, Field(ge=0.5, le=10, allow_inf_nan=False)] | None = None
    max_detour_percent: Priority | None = None


class Selection(Input):
    study_area: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
    dataset_id: Fingerprint | None = None
    snapshot_id: Fingerprint | None = None
    at: AwareDatetime | None = None
    preferences: Preferences = Field(default_factory=Preferences)
    include_segments: bool = False

    @model_validator(mode="after")
    def exclusive(self):
        if self.snapshot_id is not None and self.at is not None:
            raise ValueError("Choose either snapshot ID or exact timestamp.")
        return self


class Journey(Selection):
    origin: Point
    destination: Point
    mode: Mode = "balanced"
    alternatives: int = Field(default=3, ge=0, le=3)


class PuraJourney(Journey):
    departure_time: AwareDatetime


class DepartureWindow(PuraJourney):
    latest_departure_time: AwareDatetime
    candidate_interval_minutes: int = Field(default=30, ge=15, le=120)

    @model_validator(mode="after")
    def departure_window(self):
        if self.latest_departure_time <= self.departure_time:
            raise ValueError("Latest departure must be after earliest departure.")
        return self


class EdgePart(Input):
    edge_id: UUID
    start: Fraction = 0
    end: Fraction = 1

    @model_validator(mode="after")
    def increasing(self):
        if self.start >= self.end:
            raise ValueError("Traversal fractions must increase in the directed orientation.")
        return self


class Exposure(Selection):
    edges: list[EdgePart] = Field(min_length=1, max_length=500)


class Route(BaseModel):
    route_id: str
    modes: list[Mode]
    distance_m: float
    estimated_duration_seconds: float
    experimental_heat_exposure_score_minutes: float | None
    modeled_pm25_exposure_ug_min_m3: float | None
    modeled_pm10_exposure_ug_min_m3: float | None
    environmental_coverage: dict
    geometry: dict
    segments: list[dict] | None
    edge_ids: list[str]
    comparison: dict | None = None
    explanations: list[str] = Field(default_factory=list)


class RoutingResult(BaseModel):
    status: Literal["available", "degraded"]
    study_area: str
    dataset_id: str
    snapshot: dict | None
    algorithm: str
    effective_preferences: dict
    effective_weights: dict
    requested_mode: Mode | None = None
    objectives: dict
    origin: dict | None = None
    destination: dict | None = None
    shortest_route_id: str | None = None
    recommended_route_id: str
    distance_budget_m: float | None = None
    search_limited: bool
    routes: list[Route]
    warnings: list[str]
    graph_cache: str
    graph_access_ms: float
    attribution: str
    graph_counts: dict
