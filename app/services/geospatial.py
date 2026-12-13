import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from importlib.metadata import version
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from xml.etree import ElementTree as ET

import networkx as nx
import osmnx as ox
from pyproj import CRS, Geod, Transformer
from shapely import get_num_coordinates, make_valid, normalize, transform, union_all
from shapely.geometry import LineString, Point, box, mapping
from shapely.strtree import STRtree
from shapely.validation import explain_validity

from app.providers.osm import ATTRIBUTION, OSMSource, read_xml

ALGORITHM = "osm-walk-unsimplified-v1"
WGS84 = Geod(ellps="WGS84")
MAJOR = {"motorway", "trunk", "primary", "secondary", "tertiary"}
GREEN = {
    "forest",
    "grass",
    "wood",
    "grassland",
    "scrub",
    "meadow",
    "village_green",
    "park",
    "garden",
    "recreation_ground",
}
WALK = {
    "footway",
    "pedestrian",
    "path",
    "steps",
    "living_street",
    "residential",
    "unclassified",
    "service",
    "track",
    "tertiary",
    "secondary",
    "primary",
    "road",
    "corridor",
    "tertiary_link",
    "secondary_link",
    "primary_link",
}
ALLOWED = {"yes", "designated", "permissive", "official"}
RESTRICTED = {
    "no",
    "private",
    "permit",
    "customers",
    "agricultural",
    "forestry",
    "delivery",
    "military",
}
TYPES = {"Point", "LineString", "MultiLineString", "Polygon", "MultiPolygon"}
MAX_FEATURES = 12_000
MAX_EDGES = 30_000


def metrics_crs(lon: float, lat: float) -> CRS:
    if -80 <= lat <= 84:
        zone = max(1, min(60, int((lon + 180) // 6) + 1))
        return CRS.from_epsg((32600 if lat >= 0 else 32700) + zone)
    return CRS.from_proj4(f"+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m")


def projector(geometry):
    centre = geometry.centroid
    crs = metrics_crs(centre.x, centre.y)
    forward = Transformer.from_crs(4326, crs, always_xy=True).transform
    reverse = Transformer.from_crs(crs, 4326, always_xy=True).transform
    return crs, forward, reverse


def bounds_polygon(bounds: tuple[float, ...]):
    west, south, east, north = bounds
    if not all(map(isfinite, bounds)) or not (
        -180 <= west < east <= 180 and -90 <= south < north <= 90
    ):
        raise ValueError("Invalid geographic bounds.")
    return box(west, south, east, north)


def study_boundary(value, max_km2: float):
    if value.geom_type != "Polygon" or value.is_empty or not value.is_valid or value.has_z:
        raise ValueError("Study boundary must be a valid two-dimensional Polygon.")
    if len(value.exterior.coords) + sum(len(ring.coords) for ring in value.interiors) > 500:
        raise ValueError("Study boundary exceeds the vertex limit.")
    bounds_polygon(value.bounds)
    _, forward, _ = projector(value)
    projected = transform(value, forward, interleaved=False)
    area = projected.area
    minx, miny, maxx, maxy = projected.bounds
    if not (0 < area <= max_km2 * 1e6 and max(maxx - minx, maxy - miny) <= 4500):
        raise ValueError("Study boundary exceeds its metric area or extent limit.")
    return normalize(value), area / 1e6


def acquisition_boundary(boundary, buffer_m: int):
    _, forward, reverse = projector(boundary)
    rectangle = transform(
        transform(boundary, forward, interleaved=False).buffer(buffer_m).envelope,
        reverse,
        interleaved=False,
    )
    return bounds_polygon(rectangle.bounds)


def tags(element: ET.Element) -> dict:
    return {item.attrib["k"]: item.attrib["v"] for item in element.findall("tag")}


def accessible(values: dict) -> bool:
    road = values.get("highway")
    foot = values.get("foot")
    if road in {"construction", "proposed", "razed", "motorway", "motorway_link"}:
        return False
    if (
        values.get("area") == "yes"
        or "foot:conditional" in values
        or "access:conditional" in values
    ):
        return False
    if foot is not None:
        return foot in ALLOWED
    return road in WALK and values.get("access") not in RESTRICTED


def directionable(values: dict, reversed_edge: bool) -> bool:
    direction = values.get("oneway:foot")
    if direction is not None and direction not in {
        "yes",
        "1",
        "true",
        "-1",
        "reverse",
        "no",
        "0",
        "false",
    }:
        return False
    if direction in {"yes", "1", "true"} and reversed_edge:
        return False
    if direction in {"-1", "reverse"} and not reversed_edge:
        return False
    side = "backward" if reversed_edge else "forward"
    return (
        values.get(f"foot:{side}") in (ALLOWED | {None})
        and f"foot:{side}:conditional" not in values
    )


@dataclass
class Snapshot:
    manifest: dict
    boundary: object
    nodes: list[dict]
    edges: list[dict]
    features: list[dict]


def feature_categories(values: dict, geom) -> list[str]:
    category = []
    natural, land, leisure = (values.get(key) for key in ("natural", "landuse", "leisure"))
    polygon = geom.geom_type in {"Polygon", "MultiPolygon"}
    if polygon and values.get("building") not in {None, "no"}:
        category.append("building")
    if polygon and {natural, land, leisure} & GREEN:
        category.append("greenery")
    if natural == "tree" and geom.geom_type == "Point":
        category.append("tree")
    if natural == "water" or land == "reservoir" or values.get("waterway"):
        category.append("water")
    if polygon and land in {"residential", "commercial", "industrial"}:
        category.append("land_use")
    if values.get("highway") in MAJOR and geom.geom_type in {"LineString", "MultiLineString"}:
        category.append("major_road")
    if values.get("place") == "square" or values.get("highway") == "pedestrian":
        category.append("pedestrian_zone")
    if values.get("amenity") in {"drinking_water", "shelter", "bench"}:
        category.append("rest_facility")
    if values.get("public_transport") or values.get("highway") == "bus_stop":
        category.append("transport")
    return category


def extract_geometries(frame, raw_tags: dict, coverage) -> tuple[list[dict], dict]:
    results = []
    skipped = Counter()
    for (object_type, osm_id), row in frame.iterrows():
        geom = row.geometry
        values = raw_tags.get((object_type, int(osm_id)), {})
        if geom is None or geom.is_empty or geom.geom_type not in TYPES or geom.has_z:
            skipped["unsupported_geometry"] += 1
            continue
        flags = []
        if not geom.is_valid:
            flags.append("repaired:" + explain_validity(geom))
            geom = make_valid(geom)
        if geom.geom_type not in TYPES or geom.is_empty or not geom.is_valid:
            skipped["invalid_after_repair"] += 1
            continue
        if get_num_coordinates(geom) > 5000:
            skipped["geometry_vertex_limit"] += 1
            continue
        if not geom.intersects(coverage):
            continue
        categories = feature_categories(values, geom)
        if categories:
            results.append(
                {
                    "object_type": object_type,
                    "osm_id": int(osm_id),
                    "categories": categories,
                    "tags": values,
                    "quality_flags": flags,
                    "geometry": normalize(geom),
                }
            )
    if len(results) > MAX_FEATURES:
        raise ValueError("Feature count exceeds the ingestion limit.")
    return sorted(results, key=lambda item: (item["object_type"], item["osm_id"])), dict(skipped)


def pedestrian_graph(root: ET.Element, directory: Path, boundary):
    raw_tags = {}
    points = {}
    for element in root:
        if element.tag in {"node", "way", "relation"}:
            key = element.tag, int(element.attrib["id"])
            if key in raw_tags:
                raise ValueError("Duplicate OSM identifiers in source.")
            raw_tags[key] = tags(element)
            if element.tag == "node":
                points[key[1]] = (float(element.attrib["lon"]), float(element.attrib["lat"]))
    clean = ET.Element("osm", version="0.6")
    ways = [
        way for way in root.findall("way") if accessible(raw_tags["way", int(way.attrib["id"])])
    ]
    refs = {int(node.attrib["ref"]) for way in ways for node in way.findall("nd")}
    if not refs <= points.keys():
        raise ValueError("OSM extract has dangling walking-way node references.")
    clean.extend(node for node in root.findall("node") if int(node.attrib["id"]) in refs)
    clean.extend(sorted(ways, key=lambda way: int(way.attrib["id"])))
    graph_path = directory / "walking.osm"
    ET.ElementTree(clean).write(graph_path, encoding="utf-8")
    graph = ox.graph_from_xml(graph_path, simplify=False, retain_all=True, bidirectional=True)
    removals = []
    for u, v, key, data in graph.edges(keys=True, data=True):
        values = raw_tags["way", data["osmid"]]
        if not directionable(values, data["reversed"]) or any(
            raw_tags["node", node].get("foot") in RESTRICTED
            or (
                raw_tags["node", node].get("barrier")
                and raw_tags["node", node].get("access") in RESTRICTED
                and raw_tags["node", node].get("foot") not in ALLOWED
            )
            for node in {u, v}
        ):
            removals.append((u, v, key))
            continue
        geometry = data.get("geometry") or LineString([points[u], points[v]])
        length = WGS84.geometry_length(geometry)
        if not geometry.intersects(boundary):
            removals.append((u, v, key))
            continue
        if geometry.is_empty or not geometry.is_valid or length <= 0 or not isfinite(length):
            raise ValueError("Invalid pedestrian edge geometry or length.")
        data.update(geometry=geometry, length_m=length, tags=values)
    graph.remove_edges_from(removals)
    eligible_isolates = sum(boundary.covers(Point(points[node])) for node in nx.isolates(graph))
    graph.remove_nodes_from(list(nx.isolates(graph)))
    if not 1 <= graph.number_of_edges() <= MAX_EDGES:
        raise ValueError("Walking graph is empty or exceeds the edge limit.")
    return graph, raw_tags, eligible_isolates


def explicit_height(value):
    if isinstance(value, str):
        try:
            number = float(value.strip().removesuffix(" m"))
        except ValueError:
            return None
        if isfinite(number) and number > 0:
            return number
    return None


def area_fraction(items, footprint, denominator):
    return union_all([geom for geom, _ in items]).intersection(footprint).area / denominator


def enrich(
    edges: list[dict],
    features: list[dict],
    boundary,
    coverage,
    radii: tuple[int, ...],
    *,
    deadline: float = float("inf"),
):
    crs, forward, _ = projector(boundary)
    extent = transform(coverage, forward, interleaved=False)
    groups = defaultdict(list)
    for feature in features:
        geom = transform(feature["geometry"], forward, interleaved=False)
        for category in feature["categories"]:
            groups[category].append((geom, feature["tags"]))
        if "greenery" in feature["categories"] and feature["tags"].get("leisure") == "park":
            groups["park"].append((geom, feature["tags"]))
    trees = {name: STRtree([geom for geom, _ in entries]) for name, entries in groups.items()}

    def matches(name, geom):
        if name not in trees:
            return []
        return [groups[name][int(idx)] for idx in trees[name].query(geom, predicate="intersects")]

    for item in edges:
        if monotonic() > deadline:
            raise ValueError("Geospatial analysis exceeded the build time budget.")
        line = transform(item["geometry"], forward, interleaved=False)
        contexts = {}
        for radius in radii:
            buffer = line.buffer(radius)
            footprint = buffer.intersection(extent)
            denominator = footprint.area
            if denominator <= 0:
                raise ValueError("An edge has no supported analysis footprint.")

            buildings = matches("building", footprint)
            greens = matches("greenery", footprint)
            heights = [
                height
                for _, values in buildings
                if (height := explicit_height(values.get("height"))) is not None
            ]
            land = matches("land_use", footprint)
            land_cover = {
                use: area_fraction(
                    [(geom, values) for geom, values in land if values["landuse"] == use],
                    footprint,
                    denominator,
                )
                for use in ("residential", "commercial", "industrial")
            }
            distances = {}
            for category in ("park", "water", "rest_facility"):
                distances[f"distance_to_mapped_{category}_m"] = min(
                    (line.distance(geometry) for geometry, _ in matches(category, footprint)),
                    default=None,
                )
            completeness = min(1.0, denominator / buffer.area)
            contexts[str(radius)] = {
                "radius_m": radius,
                "covered_buffer_fraction": completeness,
                "boundary_truncated": completeness < 0.999999,
                "mapped_building_area_fraction": area_fraction(buildings, footprint, denominator),
                "mapped_building_count": len(buildings),
                "mapped_building_height_mean_m": sum(heights) / len(heights) if heights else None,
                "mapped_building_height_count": len(heights),
                "mapped_green_area_fraction": area_fraction(greens, footprint, denominator),
                "mapped_tree_count": len(matches("tree", footprint)),
                "mapped_major_road_length_density_m_per_m2": (
                    union_all([geom for geom, _ in matches("major_road", footprint)])
                    .intersection(footprint)
                    .length
                    / denominator
                ),
                "mapped_land_use_area_fractions": land_cover,
                "source_completeness": "unknown",
                **distances,
            }
        item["context"] = contexts
    return crs.to_string()


def build(
    source: OSMSource,
    slug: str,
    name: str,
    boundary,
    area: float,
    coverage,
    radii: tuple[int, ...],
    buffer_m: int,
) -> Snapshot:
    started = monotonic()
    root = read_xml(source.data)
    with TemporaryDirectory(prefix="econav-osm-") as local:
        folder = Path(local)
        graph, raw_tags, isolates = pedestrian_graph(root, folder, boundary)
        raw = folder / "features.osm"
        raw.write_bytes(source.data)
        try:
            frame = ox.features_from_xml(
                raw,
                tags={
                    key: True
                    for key in (
                        "building",
                        "leisure",
                        "natural",
                        "landuse",
                        "waterway",
                        "amenity",
                        "public_transport",
                        "place",
                        "highway",
                    )
                },
            )
            features, skipped = extract_geometries(frame, raw_tags, coverage)
        except ox._errors.InsufficientResponseError:
            features, skipped = [], {}
    nodes = [
        {
            "osm_id": int(node),
            "geometry": Point(data["x"], data["y"]),
            "tags": raw_tags["node", node],
        }
        for node, data in sorted(graph.nodes(data=True))
    ]
    node_shapes = {row["osm_id"]: row["geometry"] for row in nodes}
    edges = []
    for u, v, key, data in sorted(graph.edges(keys=True, data=True)):
        if not (
            node_shapes[u].equals(Point(data["geometry"].coords[0]))
            and node_shapes[v].equals(Point(data["geometry"].coords[-1]))
        ):
            raise ValueError("Edge geometry does not match its endpoint identifiers.")
        edges.append(
            {
                "from_osm": int(u),
                "to_osm": int(v),
                "edge_key": int(key),
                "way_ids": [int(data["osmid"])],
                "geometry": data["geometry"],
                "length_m": data["length_m"],
                "tags": data["tags"],
            }
        )
    crs = enrich(edges, features, boundary, coverage, radii, deadline=started + 120)
    software = {
        item: version(item) for item in ("osmnx", "networkx", "geopandas", "shapely", "pyproj")
    }
    config = {
        "algorithm": ALGORITHM,
        "radii_m": list(radii),
        "boundary_buffer_m": buffer_m,
        "simplified": False,
        "metric_crs": crs,
        "software": software,
    }
    identity = sha256(
        json.dumps([slug, mapping(boundary), mapping(coverage), config], sort_keys=True).encode()
    )
    for collection in (nodes, edges, features):
        for row in collection:
            identity.update(
                json.dumps(
                    row | {"geometry": mapping(row["geometry"])}, sort_keys=True, allow_nan=False
                ).encode()
            )
    meta = root.find("meta")
    fingerprint = identity.hexdigest()
    manifest = {
        "slug": slug,
        "name": name,
        "version": fingerprint,
        "area_km2": area,
        "boundary": mapping(boundary),
        "acquisition_bounds": list(coverage.bounds),
        "bbox": list(boundary.bounds),
        "source": source.source,
        "source_timestamp": meta.get("osm_base") if meta is not None else None,
        "retrieved_at": source.acquired_at.isoformat(),
        "source_sha256": sha256(source.data).hexdigest(),
        "attribution": ATTRIBUTION,
        "licence": "https://www.openstreetmap.org/copyright",
        "storage_crs": "EPSG:4326",
        "coverage_status": "mapped_coverage"
        if features and source.source.startswith("overpass_")
        else "incomplete",
        "settings": config,
        "stats": {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "enriched_edges": len(edges),
            "directed_length_m": sum(edge["length_m"] for edge in edges),
            "weak_components": nx.number_weakly_connected_components(graph),
            "strong_components": nx.number_strongly_connected_components(graph),
            "isolated_nodes_excluded": isolates,
            "graph_bbox": list(graph_bounds(nodes)),
            "highway_counts": dict(
                Counter(edge["tags"].get("highway", "unknown") for edge in edges)
            ),
            "feature_count": len(features),
            "feature_categories": dict(
                Counter(kind for item in features for kind in item["categories"])
            ),
            "skipped_features": skipped,
            "missing_edge_tag_percent": {
                tag: round(100 * sum(tag not in edge["tags"] for edge in edges) / len(edges), 2)
                for tag in ("surface", "sidewalk", "lit", "name", "wheelchair")
            },
        },
        "build_seconds": round(monotonic() - started, 3),
    }
    return Snapshot(manifest, boundary, nodes, edges, features)


def graph_bounds(nodes: list[dict]):
    return (
        min(item["geometry"].x for item in nodes),
        min(item["geometry"].y for item in nodes),
        max(item["geometry"].x for item in nodes),
        max(item["geometry"].y for item in nodes),
    )
