from math import isclose, isfinite
from statistics import mean, median, quantiles

from pydantic import BaseModel, Field, model_validator

from app.services.risk.background import value
from app.services.risk.heat_index import heat_index

ALGORITHM = "ehes-baseline-v1"
LEGEND = {"lower": [0, 25], "moderate": [25, 50], "higher": [50, 75], "very_high": [75, 100]}
NORMALIZATION = {"thermal_c": [26, 45], "solar_w_m2": [0, 800], "mapped_green_fraction": [0, 1]}
COMPONENTS = ("thermal", "solar", "geography")


class Weights(BaseModel):
    thermal: float = Field(default=0.60, ge=0, le=1, allow_inf_nan=False)
    solar: float = Field(default=0.25, ge=0, le=1, allow_inf_nan=False)
    geography: float = Field(default=0.15, ge=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def total(self):
        if not isclose(self.thermal + self.solar + self.geography, 1, abs_tol=1e-9):
            raise ValueError("Weights must sum to one.")
        return self


def clamp(value: float, lower: float, upper: float) -> float:
    return min(1.0, max(0.0, (value - lower) / (upper - lower)))


def category(score: float | None) -> str:
    if score is None:
        return "unavailable"
    return next(label for label, (_, upper) in LEGEND.items() if score <= upper)


def derived(weather: dict) -> dict:
    temperature = value(weather, "temperature_2m")
    humidity = value(weather, "relative_humidity_2m")
    try:
        return heat_index(temperature, humidity)
    except ValueError:
        return {
            **heat_index(None, None),
            "temperature_c": temperature,
            "relative_humidity_percent": humidity,
            "applicability": "invalid_input",
        }


def components(thermal: dict, weather: dict, context: dict | None) -> dict:
    hi = thermal["heat_index_c"]
    radiation = value(weather, "shortwave_radiation")
    green = context.get("mapped_green_area_fraction") if context else None
    if green is not None and (
        not isfinite(green)
        or not 0 <= green <= 1
        or context.get("boundary_truncated")
        or context.get("covered_buffer_fraction", 0) < 0.999999
    ):
        green = None
    return {
        "thermal": clamp(hi, *NORMALIZATION["thermal_c"]) if hi is not None else None,
        "solar": clamp(radiation, *NORMALIZATION["solar_w_m2"])
        if radiation is not None and radiation >= 0
        else None,
        "geography": 1 - green if green is not None else None,
    }


def score(parts: dict, weights: Weights) -> tuple[float | None, dict]:
    contributions = {
        name: (
            round(100 * parts[name] * getattr(weights, name), 8)
            if parts[name] is not None
            else None
        )
        for name in COMPONENTS
    }
    if any(value is None for value in contributions.values()):
        return None, contributions
    return round(min(100, sum(contributions.values())), 8), contributions


def distribution(values: list[float]) -> dict:
    if not values:
        return {"count": 0}
    p10, p90 = (
        (values[0], values[0])
        if len(values) == 1
        else (
            quantiles(values, n=10, method="inclusive")[0],
            quantiles(values, n=10, method="inclusive")[8],
        )
    )
    return {
        "count": len(values),
        "min": min(values),
        "max": max(values),
        "mean": mean(values),
        "median": median(values),
        "p10": p10,
        "p90": p90,
    }


def sensitivity(groups: dict[str, dict], baseline: Weights) -> dict:
    alternatives = {
        "baseline": baseline,
        "thermal_dominant": Weights(thermal=0.8, solar=0.1, geography=0.1),
        "solar_dominant": Weights(thermal=0.25, solar=0.6, geography=0.15),
        "geography_enhanced": Weights(thermal=0.45, solar=0.15, geography=0.4),
    }
    results = {}
    reference = {}
    for label, weights in alternatives.items():
        values = {key: score(parts, weights)[0] for key, parts in groups.items()}
        valid = {key: number for key, number in values.items() if number is not None}
        ranks = {}
        by_score = sorted(valid, key=valid.get, reverse=True)
        for index, key in enumerate(by_score):
            if index == 0 or valid[key] != valid[by_score[index - 1]]:
                rank = index + 1
            ranks[key] = rank
        if label == "baseline":
            reference = ranks
        shifts = [abs(rank - reference[key]) for key, rank in ranks.items()]
        results[label] = {
            "weights": weights.model_dump(),
            "distribution": distribution(list(valid.values())),
            "unavailable": len(values) - len(valid),
            "rank_changed": sum(shift > 0 for shift in shifts),
            "maximum_absolute_rank_change": max(shifts, default=0),
        }
    return results
