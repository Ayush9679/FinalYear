"""Bounded directed distance between positions on pedestrian edges."""

from heapq import heappop, heappush
from math import isfinite
from time import monotonic


def network_transition(
    graph, previous, candidate, *, max_distance, max_nodes=256, max_seconds=0.02
):
    """Return (metres, status); a bounded search is never called disconnected."""
    old, old_fraction = previous
    new, new_fraction = candidate
    if not (0 <= old_fraction <= 1 and 0 <= new_fraction <= 1):
        raise ValueError("Edge fractions must be in [0, 1].")
    if not isfinite(max_distance) or max_distance < 0:
        raise ValueError("Distance bound must be finite and nonnegative.")
    direct = (new_fraction - old_fraction) * old.length if old.id == new.id else None
    if direct is not None and direct >= 0:
        return (direct, "reachable") if direct <= max_distance else (None, "over_budget")

    reverse_aliases = (
        tuple(
            edge
            for edge in graph.aliases.get(old.physical, ())
            if edge.id != old.id and edge.coords == old.coords[::-1]
        )
        if hasattr(graph, "aliases") and hasattr(old, "physical")
        else ()
    )
    for reverse in reverse_aliases:
        if new.id == reverse.id and new_fraction >= 1 - old_fraction:
            distance = (new_fraction - (1 - old_fraction)) * reverse.length
            return (distance, "reachable") if distance <= max_distance else (None, "over_budget")

    terminal = new_fraction * new.length
    limit = max_distance - terminal
    if limit < 0:
        return None, "over_budget"
    sources = [((1 - old_fraction) * old.length, old.v)]
    sources.extend((old_fraction * edge.length, edge.v) for edge in reverse_aliases)
    queue = []
    best = {}
    for distance, node in sources:
        if distance <= limit and distance < best.get(node, float("inf")):
            best[node] = distance
            heappush(queue, (distance, node))
    if not queue:
        return None, "over_budget"
    expanded = 0
    pruned = False
    deadline = monotonic() + max_seconds
    while queue:
        if expanded >= max_nodes or monotonic() > deadline:
            return None, "search_limited"
        distance, node = heappop(queue)
        if distance != best[node]:
            continue
        if distance > limit:
            return None, "over_budget"
        if node == new.u:
            return distance + terminal, "reachable"
        expanded += 1
        for traversal in graph.outgoing.get(node, ()):
            edge = traversal.edge
            updated = distance + traversal.length
            if updated > limit:
                pruned = True
            if updated <= limit and updated < best.get(edge.v, float("inf")):
                best[edge.v] = updated
                heappush(queue, (updated, edge.v))
    return None, "over_budget" if pruned else "unreachable"
