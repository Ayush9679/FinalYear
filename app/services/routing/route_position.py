"""Project GPS onto every planned polyline segment with movement-limited selection."""

from math import cos, radians

from app.services.routing.graph import WGS84


def project_route(coords, longitude, latitude, previous_fraction=None, budget=None):
    lengths = [WGS84.inv(*a, *b)[2] for a, b in zip(coords, coords[1:], strict=False)]
    total = sum(lengths)
    if total <= 0:
        return None
    candidates = []
    prefix = 0.0
    for a, b, length in zip(coords, coords[1:], lengths, strict=False):
        if length <= 0:
            continue
        bearing = WGS84.inv(*a, *b)[0]
        toward, _, from_start = WGS84.inv(*a, longitude, latitude)
        along = max(0.0, min(length, from_start * cos(radians(toward - bearing))))
        snapped_lon, snapped_lat, _ = WGS84.fwd(*a, bearing, along)
        distance = WGS84.inv(longitude, latitude, snapped_lon, snapped_lat)[2]
        fraction = (prefix + along) / total
        allowed = (
            previous_fraction is None
            or budget is None
            or abs(fraction * total - previous_fraction * total) <= budget
        )
        candidates.append((distance, fraction, (snapped_lon, snapped_lat), allowed))
        prefix += length
    eligible = [candidate for candidate in candidates if candidate[3]]
    chosen = min(eligible or candidates, key=lambda candidate: candidate[0])
    return chosen[0], chosen[1], chosen[2], bool(eligible)
