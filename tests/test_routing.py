from types import SimpleNamespace
from uuid import UUID

import pytest
from shapely.geometry import LineString

from app.core.exceptions import AppError
from app.schemas.routing import Exposure, Journey
from app.services.routing.engine import analyze, compare, overlay, plan, search, snap, summarize
from app.services.routing.graph import Traversal, build_graph
from app.services.routing.service import DEFAULTS

POINTS = {1: (77.21, 28.63), 2: (77.211, 28.63), 3: (77.212, 28.63), 4: (77.211, 28.631)}


def graph_fixture():
    from app.services.routing.graph import WGS84

    rows = []
    for i, (u, v) in enumerate(((1, 2), (1, 2), (2, 3), (1, 4), (4, 3)), 1):
        coords = [POINTS[u], POINTS[v]]
        line = LineString(coords)
        rows.append(
            {
                "id": UUID(int=i),
                "from_osm": u,
                "to_osm": v,
                "edge_key": i,
                "way_ids": [i],
                "length_m": WGS84.geometry_length(line),
                "tags": {},
                "context": {},
                "geometry": line.wkb,
            }
        )
    return build_graph(rows, "EPSG:32643")


def point(lon, lat=28.63):
    return {"longitude": lon, "latitude": lat}


def opts(**kwargs):
    return SimpleNamespace(
        ROUTING_MAX_JOURNEY_METERS=5000,
        ROUTING_SEARCH_TIMEOUT_SECONDS=3,
        ROUTING_MAX_CANDIDATES=3,
        **kwargs,
    )


def test_parallel_direction_same_edge_and_exact_length():
    graph = graph_fixture()
    edge = graph.edges[UUID(int=1)]
    start = (edge, 0.25, POINTS[1], 0)
    finish = (edge, 0.75, POINTS[2], 0)
    parts, _ = search(
        graph, overlay(graph, start, finish), lambda arc: arc.length, 1000, float("inf")
    )
    assert len(parts) == 1 and parts[0].edge.id == edge.id
    assert parts[0].length == pytest.approx(edge.length / 2)
    assert (
        search(graph, overlay(graph, finish, start), lambda arc: arc.length, 1000, float("inf"))[0]
        is None
    )
    other = graph.edges[UUID(int=3)]
    parts, _ = search(
        graph,
        overlay(graph, (edge, 0, POINTS[1], 0), (other, 1, POINTS[3], 0)),
        lambda arc: 50 if arc.edge.id == edge.id else 1,
        1000,
        float("inf"),
    )
    assert parts[0].edge.id == UUID(int=2)


def test_constrained_heat_keeps_feasible_parallel_candidate():
    graph = graph_fixture()
    road = graph.edges
    start = (road[UUID(int=1)], 0, POINTS[1], 0)
    finish = (road[UUID(int=3)], 1, POINTS[3], 0)
    request = Journey(
        origin=point(77.21),
        destination=point(77.212),
        study_area="fixture",
        mode="heat",
        alternatives=0,
    )
    metrics = {UUID(int=i): (value, 20, 25) for i, value in enumerate((100, 25, 50, 0, 0), 1)}
    result = plan(
        graph,
        request,
        [start],
        [finish],
        metrics,
        DEFAULTS | {"max_detour_percent": 0},
        "fixture",
        None,
        opts(),
    )
    assert result["status"] == "available"
    shortest = result["objective_routes"]["shortest"]
    heat = result["objective_routes"]["heat"]
    assert heat["edge_ids"][0] == str(UUID(int=2))
    assert heat["distance_m"] == pytest.approx(shortest["distance_m"])
    assert (
        heat["experimental_heat_exposure_score_minutes"]
        < shortest["experimental_heat_exposure_score_minutes"]
    )
    assert result["objective_routes"]["pollution"]["route_id"] == shortest["route_id"]


def test_partial_exposure_totals_and_discontinuous_input():
    graph = graph_fixture()
    first, second = graph.edges[UUID(int=1)], graph.edges[UUID(int=3)]
    parts = [Traversal(first, 0.5, 1), Traversal(second, 0, 0.5)]
    result = summarize(parts, {first.id: (10, 20, 30)}, 1, "fixture", None, True, POINTS[1])
    heat = result["environmental_coverage"]["heat"]
    assert heat["complete_total"] is None and heat["known_segment_total"] == pytest.approx(
        first.length / 120 * 10
    )
    assert heat["missing_seconds"] == pytest.approx(second.length / 2)
    assert compare(result, result)["exposure"]["heat"]["reason"] == "incomplete_exposure"
    req = Exposure(study_area="fixture", edges=[{"edge_id": second.id}, {"edge_id": first.id}])
    with pytest.raises(AppError, match="continuous"):
        analyze(graph, req, {}, DEFAULTS, "fixture", None, 5000)


def test_snap_interior_and_zero_journey():
    graph = graph_fixture()
    journey = Journey(origin=point(77.2105), destination=point(77.2105), study_area="fixture")
    edges = [{"id": UUID(int=1)}]
    candidates = snap(graph, journey.origin, edges, 100)
    assert candidates[0][1] == pytest.approx(0.5, abs=1e-5)
    result = plan(graph, journey, candidates, candidates, {}, DEFAULTS, "fixture", None, opts())
    assert result["routes"][0]["distance_m"] == 0
    assert result["routes"][0]["geometry"]["type"] == "Point"


def test_no_covered_route_returns_shortest_without_fake_total():
    graph = graph_fixture()
    first, last = graph.edges[UUID(int=1)], graph.edges[UUID(int=3)]
    request = Journey(
        origin=point(77.21),
        destination=point(77.212),
        study_area="fixture",
        mode="pollution",
        alternatives=0,
    )
    result = plan(
        graph,
        request,
        [(first, 0, POINTS[1], 0)],
        [(last, 1, POINTS[3], 0)],
        {},
        DEFAULTS,
        "fixture",
        None,
        opts(),
    )
    assert result["status"] == "degraded"
    assert result["recommended_route_id"] == result["shortest_route_id"]
    assert result["routes"][0]["modeled_pm25_exposure_ug_min_m3"] is None


async def test_contract_validation_and_optional_auth(app, client_for):
    async with client_for(app) as client:
        base = "/api/v1/routes"
        assert (await client.get(base + "/modes")).status_code == 200
        request = {"origin": point(77.21), "destination": point(77.212), "study_area": "fixture"}
        response = await client.post(
            base + "/compare", json=request, headers={"Authorization": "Bearer bogus"}
        )
        assert response.status_code == 401
        assert (
            await client.post(base + "/compare", json=request | {"origin": point(181)})
        ).status_code == 422
        assert (
            await client.post(base + "/compare", json=request | {"alternatives": 10})
        ).status_code == 422
        schema = (await client.get("/openapi.json")).json()
        assert base + "/exposure" in schema["paths"]
        assert base + "/pura/optimize" in schema["paths"]
        assert base + "/pura/departure-times" in schema["paths"]
        for _ in range(8):
            assert (await client.get(base + "/modes")).status_code == 200
        assert (await client.get(base + "/modes")).status_code == 429
