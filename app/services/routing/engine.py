from collections import Counter, defaultdict
from hashlib import sha256
from heapq import heappop, heappush
from itertools import count, product
from json import dumps
from math import inf
from time import monotonic

from app.core.exceptions import AppError
from app.services.routing.graph import WGS84, Traversal, geographic_slice, position

ALGORITHM = "baseline-routing-v1"
MODES = ("shortest", "fastest", "heat", "pollution", "balanced", "personalized")
METRICS = ("heat", "pm25", "pm10")
START, END = "start", "end"
EPS = 1e-7


def snap(graph, point, rows, radius):
    result, seen = [], set()
    for row in rows:
        edge = graph.edges[row["id"]]
        if edge.physical in seen:
            continue
        fraction, xy, distance = position(edge, graph, point)
        if distance <= radius + EPS:
            seen.add(edge.physical)
            result.append((edge, fraction, xy, distance))
    return sorted(result, key=lambda item: (item[3], item[0].id))[:5]


def aliases(graph, candidate):
    edge, fraction, _, _ = candidate
    return {
        item.id: fraction if item.coords == edge.coords else 1 - fraction
        for item in graph.aliases[edge.physical]
    }


def overlay(graph, origin, destination):
    starts, ends = aliases(graph, origin), aliases(graph, destination)
    additional = defaultdict(list)
    for key, fraction in starts.items():
        edge = graph.edges[key]
        if fraction == 0:
            additional[START].append((edge.u, None))
        additional[START].append((edge.v, Traversal(edge, fraction) if fraction < 1 else None))
        if key in ends and fraction <= ends[key]:
            additional[START].append(
                (END, Traversal(edge, fraction, ends[key]) if fraction < ends[key] else None)
            )
    for key, fraction in ends.items():
        edge = graph.edges[key]
        additional[edge.u].append((END, Traversal(edge, 0, fraction) if fraction else None))
        if fraction == 1:
            additional[edge.v].append((END, None))
    return additional


def search(graph, extra, cost, budget, deadline, *, constrained=False):
    """Dijkstra with edge identities and bounded distance labels for constrained objectives."""
    order = count()
    initial = (0.0, 0.0, next(order), START, None, None)
    heap = [initial]
    labels = defaultdict(list, {START: [initial]})
    limited = False
    while heap:
        if monotonic() > deadline:
            return None, True
        state = heappop(heap)
        objective, distance, _, node, _, _ = state
        if not any(current is state for current in labels[node]):
            continue
        if node == END:
            parts = []
            while state[4] is not None:
                if state[5] is not None:
                    parts.append(state[5])
                state = state[4]
            return list(reversed(parts)), limited
        arcs = [(arc.edge.v, arc) for arc in graph.outgoing.get(node, ())]
        arcs.extend(extra.get(node, ()))
        for target, arc in arcs:
            increment = cost(arc) if arc else 0
            if increment is None:
                continue
            d = distance + (arc.length if arc else 0)
            c = objective + increment
            if d > budget + EPS:
                continue
            bucket = labels[target]
            if any(
                x[0] <= c and (x[1] <= d if constrained else (x[0], x[1]) <= (c, d)) for x in bucket
            ):
                continue
            label = (c, d, next(order), target, state, arc)
            bucket[:] = [
                x
                for x in bucket
                if not (c <= x[0] and (d <= x[1] if constrained else (c, d) <= (x[0], x[1])))
            ]
            bucket.append(label)
            if len(bucket) > 16:
                limited = True
                bucket.sort(key=lambda x: (x[0], x[1], x[2]))
                bucket.pop()
            if any(item is label for item in bucket):
                heappush(heap, label)
    return None, limited


def route_key(parts):
    return tuple((str(part.edge.id), round(part.start, 10), round(part.end, 10)) for part in parts)


def geometry(parts, fallback):
    points = []
    for part in parts:
        segment = geographic_slice(part)
        if points and WGS84.inv(*points[-1], *segment[0])[2] > 0.01:
            raise AppError(422, "DISCONTINUOUS_ROUTE", "Directed route geometry is discontinuous.")
        points.extend(segment[1:] if points else segment)
    if not points:
        return {"type": "Point", "coordinates": fallback}
    return {"type": "LineString", "coordinates": points}


def summarize(parts, metrics, speed, version, snapshot, include_segments, fallback):
    distance = sum(part.length for part in parts)
    coverage = {}
    segments = []
    for index, metric in enumerate(METRICS):
        known = [(part.length, metrics.get(part.edge.id, (None,) * 3)[index]) for part in parts]
        available = [(length, value) for length, value in known if value is not None]
        covered = sum(length for length, _ in available)
        integral = (
            sum(length / speed / 60 * value for length, value in available) if available else None
        )
        coverage[metric] = {
            "complete_total": integral
            if distance and covered >= distance - EPS
            else 0
            if not distance
            else None,
            "known_segment_total": integral,
            "known_segment_mean": integral / (covered / speed / 60) if covered else None,
            "maximum_available": max((value for _, value in available), default=None),
            "time_fraction": covered / distance if distance else None,
            "distance_fraction": covered / distance if distance else None,
            "missing_seconds": max(0, distance - covered) / speed,
            "missing_distance_m": max(0, distance - covered),
        }
    if include_segments:
        for part in parts:
            values = metrics.get(part.edge.id, (None,) * 3)
            segments.append(
                {
                    "edge_id": str(part.edge.id),
                    "name": part.edge.name,
                    "start": part.start,
                    "end": part.end,
                    "distance_m": part.length,
                    "duration_seconds": part.length / speed,
                    "geometry": {"type": "LineString", "coordinates": geographic_slice(part)},
                    "intensities": dict(zip(METRICS, values, strict=True)),
                }
            )
    return {
        "route_id": sha256(
            dumps(
                [version, snapshot, speed, route_key(parts), fallback if not parts else None]
            ).encode()
        ).hexdigest(),
        "modes": [],
        "distance_m": distance,
        "estimated_duration_seconds": distance / speed,
        "experimental_heat_exposure_score_minutes": coverage["heat"]["complete_total"],
        "modeled_pm25_exposure_ug_min_m3": coverage["pm25"]["complete_total"],
        "modeled_pm10_exposure_ug_min_m3": coverage["pm10"]["complete_total"],
        "environmental_coverage": coverage,
        "geometry": geometry(parts, fallback),
        "segments": segments if include_segments else None,
        "edge_ids": [str(part.edge.id) for part in parts],
    }


def compare(route, reference):
    differences = {}
    for metric in ("heat", "pm25"):
        a, b = (
            item["environmental_coverage"][metric]["complete_total"] for item in (reference, route)
        )
        reason = (
            "incomplete_exposure" if a is None or b is None else "zero_baseline" if a == 0 else None
        )
        differences[metric] = {
            "reduction_percent": None if reason else (a - b) / a * 100,
            "reason": reason,
        }
    distance = reference["distance_m"]
    return {
        "additional_distance_m": route["distance_m"] - distance,
        "additional_duration_seconds": route["estimated_duration_seconds"]
        - reference["estimated_duration_seconds"],
        "detour_percent": 100 * (route["distance_m"] - distance) / distance if distance else 0,
        "exposure": differences,
        "coverage_fraction_change": {
            key: b - a if a is not None and b is not None else None
            for key in METRICS
            for a, b in [
                tuple(
                    item["environmental_coverage"][key]["time_fraction"]
                    for item in (reference, route)
                )
            ]
        },
    }


def prefs_weights(values):
    raw = [values[key + "_priority"] for key in ("heat", "pollution", "time")]
    if not sum(raw):
        raise AppError(
            422, "ZERO_ROUTING_WEIGHTS", "At least one active routing priority must be positive."
        )
    return dict(
        zip(("heat", "pollution", "time"), (value / sum(raw) for value in raw), strict=True)
    )


def objective(mode, preferences):
    if mode == "heat":
        return {"heat": 1, "pollution": 0, "time": 0}
    if mode == "pollution":
        return {"heat": 0, "pollution": 1, "time": 0}
    if mode == "balanced":
        return dict.fromkeys(("heat", "pollution", "time"), 1 / 3)
    if mode == "personalized":
        return prefs_weights(preferences)
    return {"heat": 0, "pollution": 0, "time": 1}


def route_cost(arc, metrics, weights, speed):
    heat, pm, _ = metrics.get(arc.edge.id, (None,) * 3)
    if (weights["heat"] and heat is None) or (weights["pollution"] and pm is None):
        return None
    minutes = arc.length / speed / 60
    return minutes * (
        weights["time"]
        + (weights["heat"] * heat / 100 if weights["heat"] else 0)
        + (weights["pollution"] * pm / 100 if weights["pollution"] else 0)
    )


def overlap(a, b):
    other = defaultdict(list)
    for part in b:
        edge = part.edge
        interval = (
            (part.start, part.end)
            if edge.coords <= edge.coords[::-1]
            else (1 - part.end, 1 - part.start)
        )
        other[edge.physical].append(interval)
    shared = 0.0
    for part in a:
        edge = part.edge
        lo, hi = (
            (part.start, part.end)
            if edge.coords <= edge.coords[::-1]
            else (1 - part.end, 1 - part.start)
        )
        shared += edge.length * min(
            hi - lo,
            sum(max(0, min(hi, end) - max(lo, start)) for start, end in other[edge.physical]),
        )
    total = min(sum(p.length for p in a), sum(p.length for p in b))
    return min(1, shared / total) if total else 1


def plan(graph, request, origins, destinations, metrics, preferences, version, snapshot, settings):
    deadline = monotonic() + settings.ROUTING_SEARCH_TIMEOUT_SECONDS
    if not origins or not destinations:
        label = "origin" if not origins else "destination"
        raise AppError(
            404, "NO_ELIGIBLE_SNAP", f"No eligible edge is within the {label} snapping radius."
        )
    max_distance = settings.ROUTING_MAX_JOURNEY_METERS
    shortest = None
    pairs = sorted(product(origins, destinations), key=lambda pair: pair[0][3] + pair[1][3])
    limited = False
    for origin, destination in pairs:
        extra = overlay(graph, origin, destination)
        shortest, limited = search(graph, extra, lambda arc: arc.length, inf, deadline)
        if shortest is not None:
            break
        if limited:
            raise AppError(503, "ROUTING_SEARCH_LIMIT", "Route search reached its time budget.")
    if shortest is None:
        raise AppError(
            404,
            "DISCONNECTED_NETWORK",
            "No directed path connects the eligible snapped candidates.",
        )
    best_distance = sum(arc.length for arc in shortest)
    if best_distance > max_distance or len(shortest) > 500:
        raise AppError(
            422, "JOURNEY_LIMIT", "The shortest network route exceeds the journey limit."
        )
    budget = min(max_distance, best_distance * (1 + preferences["max_detour_percent"] / 100))
    speed = preferences["walking_speed_kmh"] / 3.6
    paths = {route_key(shortest): (shortest, ["shortest", "fastest"])}
    outcomes = dict.fromkeys(("shortest", "fastest"), "available")
    by_mode = dict.fromkeys(("shortest", "fastest"), route_key(shortest))
    for mode in MODES[2:]:
        if mode == "personalized" and not sum(
            preferences[key + "_priority"] for key in ("heat", "pollution", "time")
        ):
            outcomes[mode] = "no_active_preference_weights"
            continue
        weights = objective(mode, preferences)
        if best_distance == 0 or (not weights["heat"] and not weights["pollution"]):
            result, cap = shortest, False
        elif not any(
            (not weights["heat"] or values[0] is not None)
            and (not weights["pollution"] or values[1] is not None)
            for values in metrics.values()
        ):
            outcomes[mode] = "required_data_unavailable"
            continue
        else:
            result, cap = search(
                graph,
                extra,
                lambda arc, weights=weights: route_cost(arc, metrics, weights, speed),
                budget,
                deadline,
                constrained=True,
            )
        limited |= cap
        if result is None or len(result) > 500:
            outcomes[mode] = (
                "search_limited" if cap or result is not None else "no_covered_path_within_detour"
            )
            continue
        key = route_key(result)
        paths.setdefault(key, (result, []))[1].append(mode)
        outcomes[mode] = "limited_candidate" if cap else "available"
        by_mode[mode] = key
    reference_key = route_key(shortest)
    recommended_key = by_mode.get(request.mode, reference_key)
    keys = list(dict.fromkeys((reference_key, recommended_key)))
    max_results = len(keys) + request.alternatives
    for key, (parts, _) in paths.items():
        if (
            key not in keys
            and len(keys) < max_results
            and request.alternatives
            and all(overlap(parts, paths[chosen][0]) < 0.95 for chosen in keys)
        ):
            keys.append(key)

    penalties = Counter(part.edge.physical for key in keys for part in paths[key][0])
    for _ in range(settings.ROUTING_MAX_CANDIDATES):
        if len(keys) >= max_results or not request.alternatives or request.mode not in by_mode:
            break
        weights = objective(request.mode, preferences)

        def diversified(arc, weights=weights):
            base = route_cost(arc, metrics, weights, speed)
            return (
                None
                if base is None
                else base + arc.length / speed / 60 * 0.5 * penalties[arc.edge.physical]
            )

        alternative, cap = search(graph, extra, diversified, budget, deadline, constrained=True)
        limited |= cap
        if alternative is None or len(alternative) > 500:
            break
        penalties.update(part.edge.physical for part in alternative)
        key = route_key(alternative)
        if key not in keys and all(
            overlap(alternative, paths[chosen][0]) < 0.95 for chosen in keys
        ):
            paths.setdefault(key, (alternative, []))
            keys.append(key)
    ids = snapshot["id"] if snapshot else None
    routes = []
    for key in keys:
        parts, modes = paths[key]
        row = summarize(parts, metrics, speed, version, ids, request.include_segments, origin[2])
        row["modes"] = modes
        routes.append(row)
    for row in routes:
        row["comparison"] = compare(row, routes[0])
        heat = row["comparison"]["exposure"]["heat"]["reduction_percent"]
        row["explanations"] = (
            [
                "This route reduces cumulative experimental heat exposure relative to the shortest reference."
            ]
            if heat is not None and heat > 0.01
            else []
        )
        if row["comparison"]["detour_percent"] > 0.01:
            row["explanations"].append(
                "This route adds distance within the configured detour budget."
            )
        if row["environmental_coverage"]["heat"]["missing_distance_m"] > EPS:
            row["explanations"].append(
                "Experimental heat exposure is missing for part or all of this walk."
            )
        if len({values[1] for values in metrics.values() if values[1] is not None}) == 1:
            row["explanations"].append(
                "The modeled pollution concentration is shared across the study area."
            )

    objective_routes = {}
    for mode, key in by_mode.items():
        parts, _ = paths[key]
        item = summarize(parts, metrics, speed, version, ids, False, origin[2])
        item["comparison"] = compare(item, routes[0])
        objective_routes[mode] = item

    def point_dump(candidate, original):
        return {
            "original": original.model_dump(),
            "snapped": {"longitude": candidate[2][0], "latitude": candidate[2][1]},
            "off_network_distance_m": candidate[3],
            "edge_id": str(candidate[0].id),
            "fraction": candidate[1],
        }

    return {
        "status": "available"
        if request.mode in by_mode and outcomes[request.mode] == "available"
        else "degraded",
        "requested_mode": request.mode,
        "effective_weights": objective(request.mode, preferences),
        "origin": point_dump(origin, request.origin),
        "destination": point_dump(destination, request.destination),
        "distance_budget_m": budget,
        "routes": routes,
        "search_limited": limited,
        "objective_routes": objective_routes,
        "objectives": outcomes,
        "shortest_route_id": routes[0]["route_id"],
        "recommended_route_id": routes[keys.index(recommended_key)]["route_id"],
    }


def analyze(graph, request, metrics, preferences, version, snapshot, max_distance):
    parts = []
    for item in request.edges:
        edge = graph.edges.get(item.edge_id)
        if edge is None:
            raise AppError(
                404, "ROUTING_EDGE_NOT_FOUND", "A directed edge is absent from the selected graph."
            )
        parts.append(Traversal(edge, item.start, item.end))
    for left, right in zip(parts, parts[1:], strict=False):
        same = left.edge.id == right.edge.id and left.end == right.start
        connected = left.edge.v == right.edge.u and left.end == 1 and right.start == 0
        if not (same or connected):
            raise AppError(
                422,
                "DISCONTINUOUS_ROUTE",
                "The directed edges and traversal fractions are not continuous.",
            )
    if sum(part.length for part in parts) > max_distance:
        raise AppError(422, "JOURNEY_LIMIT", "The supplied route exceeds the journey limit.")
    row = summarize(
        parts,
        metrics,
        preferences["walking_speed_kmh"] / 3.6,
        version,
        snapshot["id"] if snapshot else None,
        request.include_segments,
        parts[0].edge.coords[0],
    )
    return {
        "status": "available",
        "effective_weights": {},
        "objectives": {},
        "routes": [row],
        "recommended_route_id": row["route_id"],
        "search_limited": False,
    }
