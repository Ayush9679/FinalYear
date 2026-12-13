from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.schemas.environment import Point
from app.schemas.routing import Mode, Preferences


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Start(Input):
    origin: Point
    destination: Point
    study_area: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    departure_time: AwareDatetime | None = None
    mode: Mode = "balanced"
    preferences: Preferences = Field(default_factory=Preferences)


class Location(Input):
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)
    observed_at: AwareDatetime
    accuracy_m: float = Field(gt=0, le=200, allow_inf_nan=False)
    speed_mps: float | None = Field(default=None, ge=0, le=15, allow_inf_nan=False)
    heading_degrees: float | None = Field(default=None, ge=0, lt=360, allow_inf_nan=False)
    sequence: int | None = Field(default=None, ge=0)


class SessionRef(Input):
    session_id: UUID


State = Literal["CREATED", "ACTIVE", "PAUSED", "REROUTING", "ARRIVED", "CANCELLED", "EXPIRED"]
