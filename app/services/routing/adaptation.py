"""Comparable remaining-route environmental objective and replacement policy."""


def cost(route, weights):
    heat = route.get("experimental_heat_exposure_score_minutes")
    pollution = route.get("modeled_pm25_exposure_ug_min_m3")
    duration = route.get("estimated_duration_seconds")
    if (
        duration is None
        or (weights["heat"] and heat is None)
        or (weights["pollution"] and pollution is None)
    ):
        return None
    return (
        weights["time"] * duration / 60
        + weights["heat"] * (heat or 0) / 100
        + weights["pollution"] * (pollution or 0) / 100
    )


def decision(
    current, replacement, weights, *, min_improvement_percent=5, max_extra_time_percent=15
):
    baseline, candidate = cost(current, weights), cost(replacement, weights)
    if baseline is None or candidate is None or baseline <= 0:
        return {"status": "coverage_unavailable", "improvement_percent": None}
    improvement = 100 * (baseline - candidate) / baseline

    def key(route):
        return [
            (part["edge_id"], part["start"], part["end"]) for part in route.get("traversals", [])
        ]

    if key(current) == key(replacement):
        status = "identical_route"
    elif replacement["estimated_duration_seconds"] > current["estimated_duration_seconds"] * (
        1 + max_extra_time_percent / 100
    ):
        status = "excess_travel_time"
    elif improvement < min_improvement_percent:
        status = "insufficient_improvement"
    else:
        status = "replace"
    return {
        "status": status,
        "improvement_percent": improvement,
        "current_score": baseline,
        "replacement_score": candidate,
    }
