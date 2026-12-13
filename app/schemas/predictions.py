from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat

from app.ai.dataset import Target
from app.schemas.environment import Point


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    parameter: Target
    valid_at: AwareDatetime
    initialized_at: AwareDatetime | None = None
    model_id: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None
    include_baseline: bool = False


class PredictionRequest(Options):
    location: Point


class BatchRequest(Options):
    locations: list[Point] = Field(min_length=1, max_length=10)


Eligibility = Literal[
    "experimental",
    "model_unavailable",
    "outside_evaluated_domain",
    "insufficient_features",
]


class Interval(BaseModel):
    value: FiniteFloat
    unit: str
    lower_bound: FiniteFloat
    upper_bound: FiniteFloat
    nominal_interval_coverage: float = Field(ge=0.8, le=0.95)
    method: str


class RegionalBaseline(BaseModel):
    value: FiniteFloat | None
    unit: str
    classification: str
    valid_at: AwareDatetime
    source: dict


class Prediction(BaseModel):
    status: Eligibility | Literal["regional_baseline"]
    eligibility_status: Eligibility
    parameter: Target
    location: Point
    valid_at: AwareDatetime
    initialized_at: AwareDatetime | None
    prediction: Interval | None
    model: dict | None
    baseline: RegionalBaseline | None
    provenance: dict | None
    limitations: list[str]
