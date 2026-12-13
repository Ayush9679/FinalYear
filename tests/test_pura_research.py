from datetime import UTC, datetime, timedelta

from shapely.geometry import LineString

from app.services.risk.scoring import Weights
from app.services.routing.engine import overlay
from app.services.routing.graph import build_graph
from app.services.routing.pura import Timeline, search, summarize
from tests.test_routing import POINTS, graph_fixture


def research_graph():
    source = graph_fixture()
    rows = []
    for edge in source.edges.values():
        green = 1.0 if edge.id.int in (4, 5) else 0.0
        rows.append(
            {
                "id": edge.id,
                "from_osm": edge.u,
                "to_osm": edge.v,
                "edge_key": edge.key,
                "way_ids": list(edge.ways),
                "length_m": edge.length,
                "tags": {},
                "context": {"mapped_green_area_fraction": green, "covered_buffer_fraction": 1.0},
                "geometry": LineString(edge.coords).wkb,
            }
        )
    return build_graph(rows, "EPSG:32643")


def run(graph, departure, weights):
    start = graph.edges[next(key for key in graph.edges if key.int == 1)]
    finish = graph.edges[next(key for key in graph.edges if key.int == 3)]
    extra = overlay(graph, (start, 0, POINTS[1], 0), (finish, 1, POINTS[3], 0))
    later = departure + timedelta(hours=2)
    timeline = Timeline(
        (departure, later),
        (
            {"temperature_2m": 36, "relative_humidity_2m": 50, "shortwave_radiation": 700},
            {"temperature_2m": 30, "relative_humidity_2m": 50, "shortwave_radiation": 100},
        ),
        ({"pm2_5": 30}, {"pm2_5": 30}),
        "synthetic-research-counterexample",
    )
    parts, meta = search(
        graph,
        extra,
        departure,
        1.2,
        timeline,
        weights,
        {"time": 0, "heat": 1, "pollution": 0},
        1000,
        datetime.now(UTC) + timedelta(seconds=3),
        max_total=10000,
    )
    assert parts is not None, meta
    return {
        "edge_ids": [part.edge.id.int for part in parts],
        "distance_m": sum(part.length for part in parts),
        "expanded_labels": meta["expanded_labels"],
        "exposure": summarize(parts, departure, 1.2, timeline, weights),
    }


def test_synthetic_heat_routing_prefers_green_detour_and_ablation_removes_it():
    graph = research_graph()
    departure = datetime(2026, 6, 1, 8, tzinfo=UTC)
    full = run(graph, departure, Weights(thermal=0.1, solar=0.1, geography=0.8))
    geography_removed = run(graph, departure, Weights(thermal=0.75, solar=0.25, geography=0))
    assert 4 in full["edge_ids"] and 5 in full["edge_ids"]
    assert 4 not in geography_removed["edge_ids"] and 5 not in geography_removed["edge_ids"]
