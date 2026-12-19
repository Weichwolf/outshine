"""Polygon components, source ownership and spatial queries."""

from hashlib import sha256

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import ordered_rows
from outshine.geometry.partition_cache import cached_boundary

MESH_FOOTPRINT_GRID_M = 1e-6


def mesh_footprint(mesh, *, cache=None):
    """Dissolve the projected faces, independent of their elevation and indexing."""
    vertices, faces = mesh
    xy = vertices[faces, :2]
    if cache is None or not len(xy):
        return _dissolve(xy)
    recipe = (
        "mesh-xy-v2", MESH_FOOTPRINT_GRID_M, shapely.__version__, shapely.geos_version,
        np.__version__, xy.shape, xy.dtype.str,
    )
    digest = sha256(repr(recipe).encode())
    digest.update(np.ascontiguousarray(xy))
    return cached_boundary(cache, digest.hexdigest(), lambda: _dissolve(xy))


def _triangle_outline(panels):
    """Cancel internal oriented edges before noding the projected boundary."""
    xy = shapely.get_coordinates(panels).reshape(-1, 4, 2)[:, :3]
    first, ids = ordered_rows(xy.reshape(-1, 2))
    points = xy.reshape(-1, 2)[first]
    # A common winding makes the net count across an edge equal to the
    # change in coverage, even for repeated faces and overlapping sheets.
    reverse = ~shapely.is_ccw(shapely.get_exterior_ring(panels))
    ids = ids.reshape(-1, 3)
    ids[reverse] = ids[reverse, ::-1]
    a, b = ids.ravel(), ids[:, [1, 2, 0]].ravel()
    keys = np.minimum(a, b) * len(points) + np.maximum(a, b)
    order = keys.argsort()
    keys = keys[order]
    rows = np.r_[0, np.flatnonzero(np.diff(keys)) + 1]
    counts = np.add.reduceat(np.where(a < b, 1, -1)[order], rows)
    edges = keys[rows[counts != 0]]
    # Disconnected triangles offer little cancellation. Avoid building
    # a potentially dense arrangement for arbitrary projected sheets.
    if len(edges) > len(panels):
        return None
    lines = points[np.column_stack(divmod(edges, len(points)))]

    # Remaining edges can still cross or meet partway along another edge.
    # Coverage is constant inside each noded face. Test against the original
    # triangles so nested overlaps remain filled and real holes stay empty.
    noded = shapely.node(shapely.multilinestrings(lines))
    faces = shapely.get_parts(shapely.polygonize(shapely.get_parts(noded)))
    tree = shapely.STRtree(panels)
    hits, _ = tree.query(shapely.point_on_surface(faces), predicate="intersects")
    return shapely.coverage_union_all(faces[np.unique(hits)])


def projected_union(panels, grid_size):
    """Union projected mesh panels, snapping the finished outline if requested."""
    if len(panels) >= 512 and np.all(shapely.get_num_coordinates(panels) == 4):
        try:
            outline = _triangle_outline(panels)
            if outline is not None and not outline.is_empty and outline.is_valid:
                if grid_size:
                    # Like union_all(grid_size=...), leave downstream operations
                    # at floating precision.
                    outline = shapely.set_precision(shapely.set_precision(outline, grid_size), 0)
                return outline
        except shapely.errors.GEOSException:
            pass
    return shapely.union_all(panels, grid_size=grid_size)


def _dissolve(xy):
    polygons = shapely.polygons(xy)
    # Remove round-off gaps between adjacent triangles before measuring clearance.
    panels = polygons[shapely.area(polygons) > 1e-10]
    try:
        return projected_union(panels, MESH_FOOTPRINT_GRID_M)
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
