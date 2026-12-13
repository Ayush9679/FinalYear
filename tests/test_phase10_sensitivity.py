from datetime import timedelta

import pytest

from app.services.risk.scoring import Weights
from app.services.routing.pura import Timeline, edge_intensities
from scripts.phase10_sensitivity import (
    DEPARTURE,
    adaptation_sweep,
    make_graph,
    route,
    static_departure_timeline,
    timeline,
)


def test_synthetic_changing_heat_case_changes_static_vs_temporal_selection():
    graph = make_graph()
    dynamic = timeline(heat=(38, 20), solar=(1000, 0), pm25=(100, 5))
    objective = {"time": 0, "heat": 1, "pollution": 0}
    static_route = route(graph, static_departure_timeline(dynamic), objective=objective)
    temporal_route = route(graph, dynamic, objective=objective)
    assert static_route["edge_ids"] == [1, 3]
    assert temporal_route["edge_ids"] == [4, 5]


def test_selected_routes_are_compared_under_same_frozen_temporal_context():
    graph = make_graph()
    dynamic = timeline(heat=(38, 20), solar=(1000, 0), pm25=(100, 5))
    static_route = route(graph, static_departure_timeline(dynamic))
    temporal_route = route(graph, dynamic)
    # Independently restate the hand-calculated expected values generated from
    # the known route edges, minute midpoint rule, and frozen input timeline.
    assert static_route["heat_exposure"] == 271.62187690440953
    assert temporal_route["heat_exposure"] == 31.516410886035484
    assert static_route["pm25_exposure"] == 271.62187690440953
    assert temporal_route["pm25_exposure"] == 63.2923753274236
    static_under_common = midpoint_integral(graph, static_route["edge_ids"], dynamic)
    temporal_under_common = midpoint_integral(graph, temporal_route["edge_ids"], dynamic)
    assert static_under_common == pytest.approx((72.25718729652104, 56.1883137940149))
    assert temporal_under_common == pytest.approx((31.516410886035484, 63.2923753274236))


def midpoint_integral(graph, edge_ids, field):
    """Independent route accumulator using the specified per-edge midpoint rule."""
    heat_total = pm_total = 0.0
    at = DEPARTURE
    for edge_id in edge_ids:
        edge = graph.edges[next(key for key in graph.edges if key.int == edge_id)]
        seconds = edge.length / 1.2
        pieces = max(1, int((seconds + 59) // 60))
        step = seconds / pieces
        for index in range(pieces):
            midpoint = at + timedelta(seconds=(index + 0.5) * step)
            heat, pm, _, _ = edge_intensities(edge, midpoint, field, Weights())
            heat_total += heat * step / 60
            pm_total += pm * step / 60
        at += timedelta(seconds=seconds)
    return heat_total, pm_total


def test_constant_conditions_and_forecast_horizon_controls():
    graph = make_graph()
    dynamic = timeline()
    constant = Timeline(
        dynamic.times,
        (dynamic.weather[0],) * len(dynamic.times),
        (dynamic.pollution[0],) * len(dynamic.times),
        "constant-test",
    )
    baseline = route(graph, constant)
    also_constant = route(graph, constant)
    assert baseline["edge_ids"] == also_constant["edge_ids"]
    assert baseline["heat_exposure"] == also_constant["heat_exposure"]

    short = Timeline(
        (DEPARTURE, DEPARTURE.replace(minute=1, second=30)),
        (dynamic.weather[0], dynamic.weather[1]),
        (dynamic.pollution[0], dynamic.pollution[1]),
        "short-horizon-test",
    )
    result = route(graph, short)
    assert result["status"] == "unavailable"
    assert result["heat_exposure"] is None
    assert result["heat_coverage"] == "unavailable"


def test_detour_budget_excludes_green_alternative_until_feasible():
    graph = make_graph()
    field = timeline()
    shortest_m = 195.56775137117486
    at_50 = route(graph, field, budget=shortest_m * 1.5)
    assert at_50["edge_ids"] == [1, 3]
    allowed = route(graph, field, budget=shortest_m * 1.52)
    assert allowed["edge_ids"] == [4, 5]


def test_speed_sensitivity_changes_duration_without_changing_eligibility_contract():
    graph = make_graph()
    field = timeline()
    slow = route(graph, field, speed=3 / 3.6)
    fast = route(graph, field, speed=5 / 3.6)
    assert slow["status"] == fast["status"] == "available"
    assert slow["edge_ids"] == fast["edge_ids"]
    assert slow["duration_seconds"] > fast["duration_seconds"]
    assert slow["heat_coverage"] == fast["heat_coverage"] == "complete"


def test_forecast_step_sensitivity_keeps_the_same_feasible_route():
    graph = make_graph()
    field = timeline()
    values = [route(graph, field, step=step) for step in (30, 60, 120)]
    assert [item["edge_ids"] for item in values] == [[4, 5]] * 3
    assert all(item["status"] == "available" for item in values)


def test_adaptation_threshold_sweep_isolated_and_reproducible():
    rows, controls = adaptation_sweep()
    assert len(rows) == 9
    assert sum(row["status"] == "replace" for row in rows) == 4
    assert controls == {
        "identical_route": "identical_route",
        "missing_pollution": "coverage_unavailable",
        "excess_time": "excess_travel_time",
        "insignificant": "insufficient_improvement",
    }
