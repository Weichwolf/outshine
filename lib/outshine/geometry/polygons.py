"""Polygon components, source ownership and spatial queries."""

import numpy as np
import shapely


def individual_polygons(geometries):
    """Repair each footprint independently, preserving holes and source ownership."""
    parts, owners = shapely.get_parts(geometries, return_index=True)
    invalid = ~shapely.is_valid(parts)
    if invalid.any():
        parts[invalid] = shapely.make_valid(parts[invalid])
        parts, parent = shapely.get_parts(parts, return_index=True)
        parts, descendant = shapely.get_parts(parts, return_index=True)
        owners = owners[parent[descendant]]
    polygon = (shapely.get_type_id(parts) == 3) & ~shapely.is_empty(parts)
    return parts[polygon], owners[polygon]


class FootprintIndex:
    def __init__(self, shapes):
        self.sources = tuple(shapes)
        parts, owners = shapely.get_parts(self.sources, return_index=True)
        self.index = shapely.STRtree(parts)
        self.owners = owners

    def clipped(self, scope):
        hits = self.index.query(scope, predicate="intersects")
        hits.sort()
        return shapely.intersection(scope, self.index.geometries[hits]), self.owners[
            hits
        ]

    def occupied(self, scope):
        pieces, _ = self.clipped(scope)
        return shapely.union_all(pieces)

    def capped_distance(self, points, limit):
        (samples, _), measured = self.index.query_nearest(
            points, max_distance=limit, all_matches=False, return_distance=True
        )
        distance = np.full(len(points), limit, dtype=float)
        distance[samples] = np.minimum(measured, limit)
        return distance


def occupied_in(scope, occupied, extra=()):
    """Clip a fixed obstacle or query a callback that returns local occupancy."""
    base = occupied(scope) if callable(occupied) else scope.intersection(occupied)
    if not len(extra):
        return base
    return shapely.union_all([base, *shapely.intersection(scope, extra)])


def polygons(geometry):
    if geometry.geom_type == "Polygon" and not geometry.is_empty:
        yield shapely.orient_polygons(geometry)
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from polygons(part)


def polygonal_area(geometry):
    if geometry.geom_type in {"Polygon", "MultiPolygon"}:
        return geometry
    return shapely.union_all(list(polygons(geometry)))
