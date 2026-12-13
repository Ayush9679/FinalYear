from collections import defaultdict
from dataclasses import dataclass
from math import isfinite
from types import MappingProxyType
from uuid import UUID

from pyproj import Geod, Transformer
from shapely import from_wkb
from shapely.geometry import Point
from shapely.ops import substring

from app.core.exceptions import AppError

WGS84 = Geod(ellps="WGS84")


@dataclass(frozen=True)
class Edge:
    id: UUID
    u: int
    v: int
    key: int
    ways: tuple
    length: float
    coords: tuple
    name: str | None
    context: MappingProxyType
    tags: MappingProxyType

    @property
    def physical(self):
        return (
            min(self.u, self.v),
            max(self.u, self.v),
            self.ways,
            min(self.coords, self.coords[::-1]),
        )


@dataclass(frozen=True)
class Traversal:
    edge: Edge
    start: float = 0
    end: float = 1

    @property
    def length(self):
        return self.edge.length * (self.end - self.start)


@dataclass(frozen=True)
class Graph:
    edges: MappingProxyType
    outgoing: MappingProxyType
    aliases: MappingProxyType
    nodes: MappingProxyType
    project: Transformer
    inverse: Transformer


def build_graph(rows, crs):
    outgoing, aliases = defaultdict(list), defaultdict(list)
    edges, nodes = {}, {}
    for row in rows:
        line = from_wkb(bytes(row["geometry"]))
        length = row["length_m"]
        if (
            line.geom_type != "LineString"
            or line.is_empty
            or not line.is_valid
            or not isfinite(length)
            or length <= 0
        ):
            raise AppError(503, "INVALID_GRAPH_EDGE", "Stored pedestrian edge is invalid.")
        edge = Edge(
            row["id"],
            row["from_osm"],
            row["to_osm"],
            row["edge_key"],
            tuple(row["way_ids"]),
            length,
            tuple(line.coords),
            row["tags"].get("name"),
            MappingProxyType(row["context"] or {}),
            MappingProxyType(row["tags"]),
        )
        if edge.id in edges:
            raise AppError(
                503, "INVALID_GRAPH_EDGE", "Stored pedestrian edge identity is duplicated."
            )
        for node, coord in ((edge.u, edge.coords[0]), (edge.v, edge.coords[-1])):
            if nodes.setdefault(node, coord) != coord:
                raise AppError(
                    503, "INVALID_GRAPH_TOPOLOGY", "Stored pedestrian edge endpoints disagree."
                )
        edges[edge.id] = edge
        outgoing[edge.u].append(Traversal(edge))
        aliases[edge.physical].append(edge)
    return Graph(
        MappingProxyType(edges),
        MappingProxyType({k: tuple(v) for k, v in outgoing.items()}),
        MappingProxyType({k: tuple(v) for k, v in aliases.items()}),
        MappingProxyType(nodes),
        Transformer.from_crs(4326, crs, always_xy=True),
        Transformer.from_crs(crs, 4326, always_xy=True),
    )


def projected_line(edge, graph):
    from shapely.geometry import LineString

    return LineString([graph.project.transform(*point) for point in edge.coords])


def position(edge, graph, point):
    from shapely.geometry import LineString

    target = Point(graph.project.transform(point.longitude, point.latitude))
    line = projected_line(edge, graph)
    where = line.project(target)
    snap = line.interpolate(where)
    # Apportion using geodesic length of the original coordinate segments.
    prefix = substring(line, 0, where)
    coords = [graph.inverse.transform(*xy) for xy in prefix.coords]
    snapped = graph.inverse.transform(snap.x, snap.y)
    length = WGS84.geometry_length(LineString(coords)) if len(coords) > 1 else 0
    fraction = min(1.0, max(0.0, length / edge.length))
    if fraction < 1e-8:
        fraction, snapped = 0.0, edge.coords[0]
    elif fraction > 1 - 1e-8:
        fraction, snapped = 1.0, edge.coords[-1]
    return fraction, snapped, WGS84.inv(point.longitude, point.latitude, *snapped)[2]


def geographic_slice(part):
    coords = part.edge.coords
    if part.start == 0 and part.end == 1:
        return coords
    distances = [0.0]
    for a, b in zip(coords, coords[1:], strict=False):
        distances.append(distances[-1] + WGS84.inv(*a, *b)[2])

    def at(fraction):
        if fraction == 0:
            return coords[0]
        if fraction == 1:
            return coords[-1]
        target = fraction * distances[-1]
        for i, boundary in enumerate(distances[1:]):
            if target <= boundary:
                bearing, _, _ = WGS84.inv(*coords[i], *coords[i + 1])
                return WGS84.fwd(*coords[i], bearing, target - distances[i])[:2]
        return coords[-1]

    return (
        at(part.start),
        *(
            p
            for p, distance in zip(coords, distances, strict=True)
            if part.start * distances[-1] < distance < part.end * distances[-1]
        ),
        at(part.end),
    )
