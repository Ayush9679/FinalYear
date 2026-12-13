"""Ephemeral, observation-time journey exposure accounting."""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from app.services.routing.graph import Traversal, position
from app.services.routing.pura import integrate, summarize

NAMES = ("heat", "pm25", "pm10")
VALUES = (
    "experimental_heat_exposure_score_minutes",
    "modeled_pm25_exposure_ug_min_m3",
    "modeled_pm10_exposure_ug_min_m3",
)


@dataclass(frozen=True)
class Match:
    edge_id: str
    fraction: float
    route_index: int
    route_distance: float
    distance_m: float


@dataclass
class Accounting:
    cursor: datetime | None = None
    previous: Match | None = None
    elapsed_seconds: float = 0.0
    known_seconds: dict = field(default_factory=lambda: dict.fromkeys(NAMES, 0.0))
    totals: dict = field(default_factory=lambda: dict.fromkeys(NAMES, 0.0))
    unknown_reasons: dict = field(default_factory=dict)
    provenance: dict = field(default_factory=dict)
    last_interval: dict | None = None

    def record(self, end, values, reason, fingerprint):
        if self.cursor is None:
            self.cursor = end
            return
        seconds = (end - self.cursor).total_seconds()
        if seconds <= 0:
            return
        self.elapsed_seconds += seconds
        for name, value in zip(NAMES, values, strict=True):
            if value is not None:
                self.known_seconds[name] += seconds
                self.totals[name] += value
            else:
                key = f"{name}:{reason}"
                self.unknown_reasons[key] = self.unknown_reasons.get(key, 0) + seconds
        self.last_interval = {
            "start": self.cursor.isoformat(),
            "end": end.isoformat(),
            "duration_seconds": seconds,
            "classification": reason if all(v is None for v in values) else "estimated",
            "forecast_timeline_fingerprint": fingerprint,
        }
        if fingerprint and any(value is not None for value in values):
            self.provenance[fingerprint] = self.provenance.get(fingerprint, 0) + seconds
        self.cursor = end

    def summary(self):
        known = self.known_seconds
        return {
            "methodology_version": "journey-exposure-v1; ehes-baseline-v1",
            "elapsed_tracked_seconds": self.elapsed_seconds,
            "known_partial_totals": dict(zip(NAMES, (self.totals[n] for n in NAMES), strict=True)),
            "complete_journey_totals": {
                name: self.totals[name]
                if self.elapsed_seconds and known[name] == self.elapsed_seconds
                else None
                for name in NAMES
            },
            "known_duration_seconds": known.copy(),
            "unknown_duration_seconds": {
                name: self.elapsed_seconds - known[name] for name in NAMES
            },
            "coverage_percent": {
                name: 100 * known[name] / self.elapsed_seconds if self.elapsed_seconds else 0
                for name in NAMES
            },
            "unknown_reasons_seconds": self.unknown_reasons.copy(),
            "forecast_provenance_seconds": self.provenance.copy(),
            "last_interval": self.last_interval,
        }


def route_match(graph, route, point, accuracy):
    """Project onto actual directed traversals; reject competing close projections."""
    candidates = []
    offset = 0.0
    for index, part in enumerate(route.get("traversals", [])):
        edge = graph.edges.get(UUID(part["edge_id"]))
        if edge is None:
            return None
        fraction, _, distance = position(edge, graph, point)
        if part["start"] - 1e-6 <= fraction <= part["end"] + 1e-6:
            candidates.append(
                Match(
                    part["edge_id"],
                    fraction,
                    index,
                    offset + (fraction - part["start"]) * edge.length,
                    distance,
                )
            )
        offset += part["distance_m"]
    candidates.sort(key=lambda candidate: candidate.distance_m)
    if not candidates or candidates[0].distance_m > max(accuracy, 10):
        return None
    if len(candidates) > 1 and candidates[1].distance_m - candidates[0].distance_m < 5:
        if candidates[0].edge_id != candidates[1].edge_id:
            return None
    return candidates[0]


def interval_parts(graph, route, previous, current):
    """Only contiguous portions of the active planned route are reconstructable."""
    if current.route_index < previous.route_index:
        return None
    parts = route.get("traversals", [])
    selected = []
    for index in range(previous.route_index, current.route_index + 1):
        part = parts[index]
        start = previous.fraction if index == previous.route_index else part["start"]
        end = current.fraction if index == current.route_index else part["end"]
        if end < start - 1e-6:
            return None
        if end > start:
            selected.append(Traversal(graph.edges[UUID(part["edge_id"])], start, end))
    for first, second in zip(selected, selected[1:], strict=False):
        if first.edge.v != second.edge.u:
            return None
    return selected


def estimate(parts, start, seconds, timeline, weights):
    if not parts:
        return None, "unsupported_reconstruction"
    length = sum(part.length for part in parts)
    if length == 0:
        # A stationary interval still uses the existing temporal integrator.
        part = Traversal(parts[0].edge, 0, 1)
        values, _ = integrate(part, start, part.length / seconds, timeline, weights)
        return values, "stationary"
    values = summarize(parts, start, length / seconds, timeline, weights)
    return tuple(values[key] for key in VALUES), "moving"


def remaining(graph, route, match, now, speed, timeline, weights):
    if timeline is None:
        return None
    parts = route.get("traversals", [])
    if not parts:
        return None
    first_index = match.route_index if match else 0
    selected = [
        Traversal(
            graph.edges[UUID(part["edge_id"])],
            match.fraction if match and index == match.route_index else part["start"],
            part["end"],
        )
        for index, part in enumerate(parts[first_index:], first_index)
        if part["end"] > (match.fraction if match and index == match.route_index else part["start"])
    ]
    result = summarize(selected, now, speed, timeline, weights)
    return {key: result[key] for key in VALUES} | {
        "environmental_coverage": result["environmental_coverage"],
        "forecast_timeline_fingerprint": timeline.fingerprint,
        "basis": "remaining_planned_traversals" if match else "whole_planned_route",
        "forecast_valid_until": timeline.times[-1].isoformat(),
    }
