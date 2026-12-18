"""Polygon components, source ownership and spatial queries."""

from hashlib import sha256

import numpy as np
import shapely

from outshine.geometry.partition_cache import cached_boundary

MESH_FOOTPRINT_GRID_M = 1e-6


def mesh_footprint(mesh, *, cache=None):
    """Dissolve the projected faces, independent of their elevation and indexing."""
    vertices, faces = mesh
    xy = vertices[faces, :2]
    if cache is None or not len(xy):
        return _dissolve(xy)
    recipe = (
        "mesh-xy-v1", MESH_FOOTPRINT_GRID_M, shapely.__version__, shapely.geos_version,
        np.__version__, xy.shape, xy.dtype.str,
    )
    digest = sha256(repr(recipe).encode())
    digest.update(np.ascontiguousarray(xy))
    return cached_boundary(cache, digest.hexdigest(), lambda: _dissolve(xy))


def _dissolve(xy):
    polygons = shapely.polygons(xy)
    # Remove round-off gaps between adjacent triangles before measuring clearance.
    panels = polygons[shapely.area(polygons) > 1e-10]
    try:
        return shapely.union_all(panels, grid_size=MESH_FOOTPRINT_GRID_M)
    except shapely.errors.GEOSException:
        # Narrow grade cuts can collapse while the fixed-precision union nodes
        # its edges. Resolve the topology first, then snap the outer rings.
        return shapely.set_precision(shapely.union_all(panels), MESH_FOOTPRINT_GRID_M)


def simple_parts(geometries):
    """Split nested collections for spatial queries, retaining holes and lines."""
    parts = shapely.get_parts(geometries)
    while np.any(shapely.get_type_id(parts) >= shapely.GeometryType.MULTIPOINT):
        parts = shapely.get_parts(parts)
    return parts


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
