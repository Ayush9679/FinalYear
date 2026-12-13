"""Bounded, no-wait, forecast-timeline routing primitives for PURA."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from heapq import heappop, heappush
from itertools import count

from app.services.risk.scoring import Weights, components, derived, score
from app.services.routing.engine import END, START

ALGORITHM = "pura-v1"


@dataclass(frozen=True)
class Timeline:
    """Hourly provider background values; linear interpolation is explicit."""

    times: tuple[datetime, ...]
    weather: tuple[dict, ...]
    pollution: tuple[dict, ...]
    fingerprint: str

    def value(self, at: datetime, field: str, *, pollution: bool = False):
        values = self.pollution if pollution else self.weather
        if not self.times or at < self.times[0] or at > self.times[-1]:
            return None, "outside_forecast_horizon"
        for index, right in enumerate(self.times):
            if at == right:
                return values[index].get(field), "provider_hour"
            if at < right:
                left = index - 1
                a, b = values[left].get(field), values[index].get(field)
                if a is None or b is None:
                    return None, "missing_provider_value"
                fraction = (at - self.times[left]).total_seconds() / (
                    right - self.times[left]
                ).total_seconds()
                return a + fraction * (b - a), "linear_interpolation"
        return None, "outside_forecast_horizon"


def from_series(weather, pollution):
    """Freeze aligned provider series into a single immutable route bundle."""
    common = tuple(stamp for stamp in weather.valid_times if stamp in set(pollution.valid_times))
    if len(common) < 2:
        raise ValueError("Forecast products lack a shared hourly timeline.")
    weather_index = {stamp: index for index, stamp in enumerate(weather.valid_times)}
    pollution_index = {stamp: index for index, stamp in enumerate(pollution.valid_times)}
    weather_values = tuple(
        {name: column.values[weather_index[stamp]] for name, column in weather.parameters.items()}
        for stamp in common
    )
    pollution_values = tuple(
        {
            name: column.values[pollution_index[stamp]]
            for name, column in pollution.parameters.items()
        }
        for stamp in common
    )
    # Include the values as well as validity times: a timeline identity must not
    # collide when a provider revises a forecast on the same hourly grid.
    material = repr((common, weather_values, pollution_values)).encode()
    return Timeline(common, weather_values, pollution_values, sha256(material).hexdigest())


def summarize(parts, departure, speed, timeline, weights):
    current = departure
    totals = [0.0, 0.0, 0.0]
    complete = [True, True, True]
    for part in parts:
        values, _ = integrate(part, current, speed, timeline, weights)
        for index, value in enumerate(values):
            if value is None:
                complete[index] = False
            else:
                totals[index] += value
        current += timedelta(seconds=part.length / speed)
    return {
        "departure_time": departure.isoformat(),
        "estimated_arrival_time": current.isoformat(),
        "experimental_heat_exposure_score_minutes": totals[0] if complete[0] else None,
        "modeled_pm25_exposure_ug_min_m3": totals[1] if complete[1] else None,
        "modeled_pm10_exposure_ug_min_m3": totals[2] if complete[2] else None,
        "environmental_coverage": {
            "heat": "complete" if complete[0] else "partial_or_unavailable",
            "pm25": "complete" if complete[1] else "partial_or_unavailable",
            "pm10": "complete" if complete[2] else "partial_or_unavailable",
        },
    }


def edge_intensities(edge, at: datetime, timeline: Timeline, weights: Weights):
    weather = {}
    reasons = []
    for field in ("temperature_2m", "relative_humidity_2m", "shortwave_radiation"):
        weather[field], reason = timeline.value(at, field)
        reasons.append(reason)
    context = dict(edge.context)
    source = {"parameters": {key: {"value": value} for key, value in weather.items()}}
    thermal = derived(source)
    heat, _ = score(components(thermal, source, context), weights)
    pm25, pollution_reason = timeline.value(at, "pm2_5", pollution=True)
    pm10, _ = timeline.value(at, "pm10", pollution=True)
    return heat, pm25, pm10, {"heat": sorted(set(reasons)), "pollution": pollution_reason}


def integrate(part, entered_at, speed, timeline, weights):
    """Midpoint integration in one-minute pieces; never imputes absent values."""
    seconds = part.length / speed
    pieces = max(1, int((seconds + 59) // 60))
    step = seconds / pieces
    totals = [0.0, 0.0, 0.0]
    known = [True, True, True]
    statuses = []
    for index in range(pieces):
        at = entered_at + timedelta(seconds=(index + 0.5) * step)
        heat, pm25, pm10, status = edge_intensities(part.edge, at, timeline, weights)
        statuses.append(status)
        for offset, value in enumerate((heat, pm25, pm10)):
            if value is None:
                known[offset] = False
            else:
                totals[offset] += value * step / 60
    return tuple(
        total if complete else None for total, complete in zip(totals, known, strict=True)
    ), statuses


def search(
    graph,
    extra,
    departure,
    speed,
    timeline,
    weights,
    objective,
    budget,
    deadline,
    *,
    step=60,
    max_labels=50,
    max_total=100000,
):
    """Approximate time-discretized multi-label search with no intermediate waiting.

    Labels retain arrival time buckets, distance, and objective cost.  This is
    not a claim of global continuous-time Pareto optimality.
    """
    order, queue, labels = count(), [], {}
    first = (0.0, 0.0, departure, next(order), START, None, None)
    heappush(queue, first)
    labels[(START, 0)] = [first]
    expanded = 0
    limited = False
    while queue:
        if datetime.now(departure.tzinfo) > deadline:
            return None, {"limited": True, "reason": "time_budget", "expanded_labels": expanded}
        cost, distance, arrival, _, node, previous, arc = heappop(queue)
        if node == END:
            parts = []
            while previous is not None:
                if arc is not None:
                    parts.append(arc)
                cost, distance, arrival, _, node, previous, arc = previous
            return list(reversed(parts)), {"limited": limited, "expanded_labels": expanded}
        expanded += 1
        if expanded > max_total:
            return None, {"limited": True, "reason": "label_budget", "expanded_labels": expanded}
        arcs = [(item.edge.v, item) for item in graph.outgoing.get(node, ())] + list(
            extra.get(node, ())
        )
        # PURA has a no-wait policy.  Without this guard a time-dependent cost
        # could make a cycle a synthetic way of waiting for improved weather.
        ancestors, cursor = {node}, previous
        while cursor is not None:
            ancestors.add(cursor[4])
            cursor = cursor[5]
        for target, candidate in arcs:
            if target != END and target in ancestors:
                continue
            length = candidate.length if candidate else 0
            next_distance = distance + length
            if next_distance > budget:
                continue
            duration = length / speed if candidate else 0
            values, _ = (
                integrate(candidate, arrival, speed, timeline, weights)
                if candidate
                else ((0, 0, 0), [])
            )
            heat, pm25, _ = values
            if (objective["heat"] and heat is None) or (objective["pollution"] and pm25 is None):
                continue
            increment = (
                objective["time"] * duration / 60
                + objective["heat"] * (heat or 0) / 100
                + objective["pollution"] * (pm25 or 0) / 100
            )
            next_arrival = arrival + timedelta(seconds=duration)
            bucket = int((next_arrival - departure).total_seconds() // step)
            key = (target, bucket)
            candidate_label = (
                cost + increment,
                next_distance,
                next_arrival,
                next(order),
                target,
                (cost, distance, arrival, 0, node, previous, arc),
                candidate,
            )
            existing = labels.setdefault(key, [])
            if any(item[0] <= candidate_label[0] and item[1] <= next_distance for item in existing):
                continue
            existing.append(candidate_label)
            if len(existing) > max_labels:
                existing.sort(key=lambda item: (item[0], item[1], item[3]))
                existing.pop()
                limited = True
            if candidate_label in existing:
                heappush(queue, candidate_label)
    return None, {"limited": limited, "reason": "no_feasible_label", "expanded_labels": expanded}
