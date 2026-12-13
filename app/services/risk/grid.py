from math import ceil, floor, fsum

from shapely import transform
from shapely.geometry import MultiPolygon, box
from shapely.strtree import STRtree

from app.services.risk.scoring import category


def polygon_parts(geometry):
    if geometry.geom_type == "Polygon":
        return [geometry] if not geometry.is_empty else []
    if geometry.geom_type == "MultiPolygon":
        return list(geometry.geoms)
    if geometry.geom_type == "GeometryCollection":
        return [part for item in geometry.geoms for part in polygon_parts(item)]
    return []


def make_grid(boundary, size: int, maximum: int):
    if size not in {50, 100, 250} or boundary.is_empty or not boundary.is_valid:
        raise ValueError("Invalid grid configuration.")
    x1, y1, x2, y2 = boundary.bounds
    minx, miny, maxx, maxy = floor(x1 / size), floor(y1 / size), ceil(x2 / size), ceil(y2 / size)
    if not 0 < (maxx - minx) * (maxy - miny) <= maximum:
        raise ValueError("Candidate grid exceeds the cell budget.")
    cells = []
    for x in range(minx, maxx):
        for y in range(miny, maxy):
            clipped = boundary.intersection(box(x * size, y * size, (x + 1) * size, (y + 1) * size))
            polygon = MultiPolygon(polygon_parts(clipped))
            if polygon.area > 0:
                if not polygon.is_valid:
                    raise ValueError("Grid clipping produced invalid geometry.")
                cells.append((f"{x}:{y}", polygon))
    return cells


def aggregate(cells, roads, reverse):
    shapes = [item[1] for item in cells]
    tree = STRtree(shapes)
    contributions = [[] for _ in cells]
    for line, score in roads:
        remaining = line
        for index in sorted(tree.query(line, predicate="intersects")):
            shape = shapes[index]
            length = remaining.intersection(shape).length
            if length > 0:
                contributions[index].append((length, score))
                # A line coincident with a cell border is allocated to the first cell only.
                remaining = remaining.difference(shape)
                if remaining.is_empty:
                    break
    result = []
    for (identifier, shape), pieces in zip(cells, contributions, strict=True):
        known = [(size, score) for size, score in pieces if score is not None]
        scored_length = fsum(length for length, _ in known)
        total_length = fsum(length for length, _ in pieces)
        score = (
            round(fsum(length * number for length, number in known) / scored_length, 8)
            if scored_length
            else None
        )
        geometry = transform(shape, reverse, interleaved=False)
        if not geometry.is_valid:
            raise ValueError("Inverse projection produced invalid grid geometry.")
        result.append(
            {
                "cell_id": identifier,
                "geometry": geometry,
                "area_m2": shape.area,
                "score": score,
                "details": {
                    "physical_edge_count": len(pieces),
                    "scored_edge_count": len(known),
                    "road_length_m": total_length,
                    "scored_length_m": scored_length,
                    "category": category(score),
                    "quality": "empty"
                    if not pieces
                    else "unavailable"
                    if not known
                    else "partial"
                    if len(known) < len(pieces)
                    else "complete",
                },
            }
        )
    return result
