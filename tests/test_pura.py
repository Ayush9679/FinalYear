from datetime import UTC, datetime, timedelta

from app.services.risk.scoring import Weights
from app.services.routing.graph import Traversal
from app.services.routing.pura import Timeline, integrate
from tests.test_routing import graph_fixture


def timeline():
    start = datetime(2026, 6, 1, 8, tzinfo=UTC)
    return Timeline(
        (start, start + timedelta(hours=1)),
        (
            {"temperature_2m": 30, "relative_humidity_2m": 50, "shortwave_radiation": 100},
            {"temperature_2m": 34, "relative_humidity_2m": 50, "shortwave_radiation": 300},
        ),
        ({"pm2_5": 20, "pm10": 40}, {"pm2_5": 40, "pm10": 80}),
        "fixture",
    )


def test_timeline_marks_interpolation_and_integrates_minutes():
    field = timeline()
    value, source = field.value(datetime(2026, 6, 1, 8, 30, tzinfo=UTC), "pm2_5", pollution=True)
    assert value == 30 and source == "linear_interpolation"
    graph = graph_fixture()
    edge = graph.edges[next(iter(graph.edges))]
    totals, status = integrate(
        Traversal(edge), datetime(2026, 6, 1, 8, 30, tzinfo=UTC), 1, field, Weights()
    )
    assert totals[1] is not None and totals[1] > 0 and status


def test_timeline_does_not_extrapolate_or_replace_missing_with_zero():
    field = timeline()
    assert field.value(datetime(2026, 6, 1, 10, tzinfo=UTC), "pm2_5", pollution=True)[0] is None
    graph = graph_fixture()
    edge = graph.edges[next(iter(graph.edges))]
    totals, _ = integrate(
        Traversal(edge), datetime(2026, 6, 1, 10, tzinfo=UTC), 1, field, Weights()
    )
    assert totals == (None, None, None)
