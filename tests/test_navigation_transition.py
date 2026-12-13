"""Synthetic directed-network acceptance tests; lengths are deliberate metres."""

from types import SimpleNamespace
from uuid import UUID

import pytest

from app.services.routing.service import Routing
from app.services.routing.transition import network_transition


def graph(*specs):
    edges = {}
    outgoing = {}
    for number, u, v, length in specs:
        edge = SimpleNamespace(id=UUID(int=number), u=u, v=v, length=length)
        edges[number] = edge
        outgoing.setdefault(u, []).append(SimpleNamespace(edge=edge, length=length))
    return SimpleNamespace(edges=edges, outgoing=outgoing)


def test_partial_edge_transition_is_150_metres_and_budgeted():
    g = graph((1, 1, 2, 100), (2, 2, 3, 80), (3, 3, 4, 60))
    previous, candidate = (g.edges[1], 0.60), (g.edges[3], 0.50)
    assert network_transition(g, previous, candidate, max_distance=100) == (None, "over_budget")
    distance, status = network_transition(g, previous, candidate, max_distance=200)
    assert status == "reachable"
    assert distance == pytest.approx(150)  # 40 + 80 + 30


def test_disconnected_nearby_edge_and_grade_separated_crossing():
    g = graph((1, 1, 2, 100), (2, 8, 9, 60))
    # The edge geometries may intersect; node IDs alone define connectivity.
    assert network_transition(g, (g.edges[1], 0.6), (g.edges[2], 0.5), max_distance=200) == (
        None,
        "unreachable",
    )


def test_parallel_directed_edges_preserve_identity_and_partial_distance():
    g = graph((1, 1, 2, 100), (2, 1, 2, 120), (3, 2, 3, 60))
    assert network_transition(g, (g.edges[1], 0.6), (g.edges[3], 0.5), max_distance=200)[
        0
    ] == pytest.approx(70)
    assert network_transition(g, (g.edges[2], 0.6), (g.edges[3], 0.5), max_distance=200)[
        0
    ] == pytest.approx(78)


def test_same_edge_and_legal_reverse_movement():
    g = graph((1, 1, 2, 100), (2, 2, 1, 100))
    assert network_transition(g, (g.edges[1], 0.2), (g.edges[1], 0.7), max_distance=60)[
        0
    ] == pytest.approx(50)
    # Returning to the earlier position on the same directed edge requires the reverse edge.
    assert network_transition(g, (g.edges[1], 0.7), (g.edges[1], 0.2), max_distance=200)[
        0
    ] == pytest.approx(150)
    assert network_transition(g, (g.edges[1], 0.7), (g.edges[2], 0.8), max_distance=200)[
        0
    ] == pytest.approx(110)


def test_reverse_alias_can_leave_previous_partial_position_toward_origin_node():
    forward = SimpleNamespace(
        id=UUID(int=1),
        u=1,
        v=2,
        length=100,
        coords=((77, 28), (77.001, 28)),
        physical="road",
    )
    reverse = SimpleNamespace(
        id=UUID(int=2),
        u=2,
        v=1,
        length=100,
        coords=forward.coords[::-1],
        physical="road",
    )
    branch = SimpleNamespace(id=UUID(int=3), u=1, v=3, length=80)
    g = SimpleNamespace(
        aliases={"road": (forward, reverse)},
        outgoing={1: [SimpleNamespace(edge=branch, length=80)]},
    )
    # Five metres backwards to the junction, then forty metres into the branch.
    assert network_transition(g, (forward, 0.05), (branch, 0.5), max_distance=50) == (
        pytest.approx(45),
        "reachable",
    )
    assert network_transition(g, (forward, 0.05), (branch, 0.5), max_distance=40) == (
        None,
        "over_budget",
    )
    assert network_transition(g, (forward, 0.7), (reverse, 0.8), max_distance=60) == (
        pytest.approx(50),
        "reachable",
    )


def test_search_bound_exhaustion_is_not_disconnection():
    g = graph((1, 1, 2, 100), (2, 2, 3, 80), (3, 3, 4, 60))
    assert network_transition(
        g, (g.edges[1], 0.6), (g.edges[3], 0.5), max_distance=200, max_nodes=0
    ) == (None, "search_limited")


async def test_match_location_applies_network_budget(monkeypatch):
    from app.services.routing import service as module

    g = graph((1, 1, 2, 100), (2, 2, 3, 80), (3, 3, 4, 60))
    old, new = g.edges[1], g.edges[3]
    g.edges = {edge.id: edge for edge in g.edges.values()}
    candidate = (new, 0.5, (77.0, 28.0), 1.0)

    class Database:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

    async def dataset(*_):
        return {"version": "fixture", "settings": {"metric_crs": "EPSG:32643"}}

    async def cover(*_):
        pass

    async def nearby(*_, **__):
        return [{"id": new.id}]

    async def cached(*_):
        return SimpleNamespace(data=g)

    monkeypatch.setattr(module.routing, "dataset", dataset)
    monkeypatch.setattr(module.routing, "cover", cover)
    monkeypatch.setattr(module.routing, "nearest_candidates", nearby)
    monkeypatch.setattr(module, "snap", lambda *_: [candidate])
    cfg = SimpleNamespace(
        ROUTING_GRAPH_CACHE_MAX_ENTRIES=1,
        ROUTING_MAX_CONCURRENT_SEARCHES=1,
        GEOSPATIAL_MAX_SNAP_DISTANCE_METERS=100,
        ROUTING_MAX_SNAP_DISTANCE_METERS=100,
    )
    service = Routing(cfg, Database)
    service.graphs.get = cached
    point = SimpleNamespace(longitude=77.0, latitude=28.0)
    context = {"coordinate": (77.0, 28.0), "edge_id": str(old.id), "fraction": 0.6}
    assert await service.match_location("fixture", point, context | {"elapsed_seconds": 16}) == []
    assert await service.match_location("fixture", point, context | {"elapsed_seconds": 50}) == [
        candidate
    ]
