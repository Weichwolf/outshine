"""Polygon components, source ownership and spatial queries."""

from contextlib import suppress
from contextvars import ContextVar

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import ordered_rows
from outshine.geometry.partition_cache import cache_digest, cached_boundary
from outshine.geometry.point_grid import PointGrid

MESH_FOOTPRINT_GRID_M = 1e-6
simple_ring_kernel = ContextVar("simple_ring_kernel", default=None)


def mesh_footprint(mesh, *, cache=None):
    """Dissolve the projected faces, independent of their elevation and indexing."""
    vertices, faces = mesh
    xy = vertices[faces, :2]
    if cache is None or not len(xy):
        return _dissolve(xy)
    recipe = (
        "mesh-xy-v4", MESH_FOOTPRINT_GRID_M, shapely.__version__, shapely.geos_version,
        np.__version__, xy.shape, xy.dtype.str,
    )
    digest = cache_digest(repr(recipe).encode())
    digest.update(np.ascontiguousarray(xy))
    return cached_boundary(cache, digest.hexdigest(), lambda: _dissolve(xy))


def _outline_chains(points, edges):
    """Join unique edges of lexicographically sorted vertices as in line_merge."""
    vertex = edges.ravel()
    rays = np.arange(len(vertex))
    degree = np.bincount(vertex, minlength=len(points))
    paired = degree[vertex] == 2
    if np.count_nonzero(paired) < len(edges):
        return None
    # At a degree-two vertex, summing the two outgoing indices identifies
    # the other ray without sorting the adjacency lists.
    total = np.bincount(vertex, weights=rays).astype(np.intp)
    link = rays.copy()
    link[rays[paired] ^ 1] = total[vertex[paired]] - rays[paired]

    # A cycle never reaches a junction. Open it at the least vertex in
    # lexicographic XY order, after all junction chains have been marked.
    end = link
    least = vertex
    for _ in range(len(edges).bit_length()):
        least = np.minimum(least, least[end])
        end = end[end]
    cycle = paired[end ^ 1]
    heads = ~paired | (cycle & (vertex == least))
    link[rays[heads] ^ 1] = rays[heads] ^ 1
    steps = (link != rays).astype(np.intp)
    while np.any(link[link] != link):
        steps += steps[link]
        link = link[link]

    # Visit starts in XY order, then counterclockwise from the positive X
    # axis at a common node. Keep the first traversal on orientation ties.
    starts = rays[heads]
    delta = points[vertex[starts ^ 1]] - points[vertex[starts]]
    angle = np.arctan2(delta[:, 1], delta[:, 0]) % (2 * np.pi)
    order = np.lexsort((angle, vertex[starts], cycle[starts]))
    starts = starts[order]
    # Preserve stable order on coincident axis-aligned rays. Defer any
    # unresolved orientation at a junction to the robust line merger.
    close = np.flatnonzero((np.diff(angle[order]) < 1e-12) & (np.diff(vertex[starts]) == 0))
    if len(close):
        a, b = starts[close], starts[close + 1]
        corners = points[vertex[np.column_stack((a, a ^ 1, b ^ 1))]]
        axial = (np.ptp(corners, axis=1) == 0).any(axis=1)
        if not shapely.is_ccw(shapely.linearrings(corners[~axial])).all():
            return None
    rank = np.empty_like(rays)
    rank[starts] = np.arange(len(starts))
    other = link ^ 1
    first = other[rays ^ 1]
    forward = rank[first] < rank[other]
    starts = starts[forward[starts]]
    sizes = steps[starts] + 2
    tails = sizes.cumsum() - 1
    rank[starts] = tails
    path = rays[forward]
    slots = rank[first[path]] - steps[path] - 1
    nodes = np.empty(tails[-1] + 1, dtype=np.intp)
    nodes[slots] = vertex[path]
    nodes[tails] = vertex[other[starts]]
    # Follow the majority of original segment directions.
    votes = np.bincount(rank[first[path]], weights=1 - 2 * (path % 2))
    reverse = votes[tails] < 0
    groups = np.repeat(np.arange(len(starts)), sizes)
    flip = np.flatnonzero(reverse[groups])
    nodes[flip] = nodes[(2 * tails - sizes + 1)[groups[flip]] - flip]
    return shapely.multilinestrings(shapely.linestrings(points[nodes], indices=groups))


def _triangle_outline(xy, reverse, grid_size, panels=None):
    """Cancel internal oriented edges before noding the projected boundary."""
    first, ids = ordered_rows(xy.reshape(-1, 2))
    points = xy.reshape(-1, 2)[first]
    # A common winding makes the net count across an edge equal to the
    # change in coverage, even for repeated faces and overlapping sheets.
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
    if len(edges) > len(xy):
        return None
    pairs = np.column_stack(divmod(edges, len(points)))

    # Remaining edges can still cross or meet partway along another edge.
    # Coverage is constant inside each noded face. Test against the original
    # triangles so nested overlaps remain filled and real holes stay empty.
    network = _outline_chains(points, pairs) if len(pairs) >= 1024 else None
    if network is None:
        network = shapely.multilinestrings(points[pairs])
        if len(pairs) >= 128:
            network = shapely.line_merge(network)
    try:
        noded = shapely.node(network)
    except shapely.errors.GEOSException:
        # Nearly coincident cuts can defeat iterative noding. Retry the
        # boundary with robust overlay before dissolving every triangle.
        noded = shapely.union_all(network)
    faces = shapely.get_parts(shapely.polygonize(shapely.get_parts(noded)))
    samples = shapely.point_on_surface(faces)
    # Index the much smaller set of outline samples. Only triangles whose
    # bounds contain a sample need a polygon for the exact contact test.
    a, b, c = xy.transpose(1, 0, 2)
    # Many small panels can share one coarse sample cell. Size the grid
    # for the mesh as well to bound the number of spurious contacts.
    pairs = PointGrid(shapely.get_coordinates(samples), target_cells=len(xy)).pairs(
        np.minimum(np.minimum(a, b), c), np.maximum(np.maximum(a, b), c),
    )
    if pairs is None:
        tree = shapely.STRtree(shapely.polygons(xy) if panels is None else panels)
        hits, _ = tree.query(samples, predicate="intersects")
    else:
        rows, hits = pairs
        hits = hits[shapely.intersects(shapely.polygons(xy[rows]), samples[hits])]
    outline = shapely.coverage_union_all(faces[np.unique(hits)])
    if outline.is_empty or not outline.is_valid:
        return None
    if grid_size:
        # Like union_all(grid_size=...), leave downstream operations at floating precision.
        outline = shapely.set_precision(shapely.set_precision(outline, grid_size), 0)
    return outline


def projected_union(panels, grid_size):
    """Union projected mesh panels, snapping the finished outline if requested."""
    if len(panels) >= 512 and np.all(shapely.get_num_coordinates(panels) == 4):
        with suppress(shapely.errors.GEOSException):
            xy = shapely.get_coordinates(panels).reshape(-1, 4, 2)[:, :3]
            reverse = ~shapely.is_ccw(shapely.get_exterior_ring(panels))
            outline = _triangle_outline(xy, reverse, grid_size, panels)
            if outline is not None:
                return outline
    return shapely.union_all(panels, grid_size=grid_size)


def projected_triangles(xy, grid_size, minimum_area):
    """Filter and orient triangle batches before constructing GEOS objects."""
    if len(xy) >= 512 and np.isfinite(xy).all():
        xy = np.asarray(xy, dtype=float)
        a, b, c = xy.transpose(1, 2, 0)
        left = (b[0] - a[0]) * (c[1] - a[1])
        right = (b[1] - a[1]) * (c[0] - a[0])
        signed = left - right
        keep = abs(signed) > 2 * minimum_area
        reverse = signed < 0
        # Keep both the area cutoff and winding robust under cancellation.
        error = 16 * np.finfo(float).eps * (abs(left) + abs(right))
        uncertain = abs(abs(signed) - 2 * minimum_area) <= error
        if uncertain.any():
            panels = shapely.polygons(xy[uncertain])
            keep[uncertain] = shapely.area(panels) > minimum_area
            reverse[uncertain] = ~shapely.is_ccw(shapely.get_exterior_ring(panels))
        if keep.sum() >= 512:
            with suppress(shapely.errors.GEOSException):
                outline = _triangle_outline(xy[keep], reverse[keep], grid_size)
                if outline is not None:
                    return outline
    panels = shapely.polygons(xy)
    return shapely.union_all(panels[shapely.area(panels) > minimum_area], grid_size=grid_size)


def _dissolve(xy):
    try:
        if xy.shape[1:] == (3, 2):
            return projected_triangles(xy, MESH_FOOTPRINT_GRID_M, 1e-10)
        panels = shapely.polygons(xy)
        return projected_union(panels[shapely.area(panels) > 1e-10], MESH_FOOTPRINT_GRID_M)
    except shapely.errors.GEOSException:
        # Narrow grade cuts can collapse while the fixed-precision union nodes
        # its edges. Resolve the topology first, then snap the outer rings.
        polygons = shapely.polygons(xy)
        panels = polygons[shapely.area(polygons) > 1e-10]
        return shapely.set_precision(shapely.union_all(panels), MESH_FOOTPRINT_GRID_M)


def simple_parts(geometries):
    """Split nested collections for spatial queries, retaining holes and lines."""
    parts = shapely.get_parts(geometries)
    while np.any(shapely.get_type_id(parts) >= shapely.GeometryType.MULTIPOINT):
        parts = shapely.get_parts(parts)
    return parts


def covered_samples(areas, xy, *, points=None):
    """Test membership in any indexed polygon, bounding overlap pairs per batch."""
    covered = np.zeros(len(xy), dtype=bool)
    batch = max(1, (1 << 20) // max(1, len(areas)))
    for start in range(0, len(xy), batch):
        rows = slice(start, start + batch)
        samples = shapely.points(xy[rows]) if points is None else points[rows]
        hits, owners = areas.query(samples)
        ids = start + hits
        inside = shapely.intersects_xy(areas.geometries[owners], *xy[ids].T)
        covered[ids[inside]] = True
    return covered


def _sparse_envelopes(parts):
    # Stacks of coincident footprints have no useful separation. Limit
    # both the first query and total overlap before clustering in GEOS.
    tree = shapely.STRtree(parts)
    budget = 24 * len(parts)
    batch = max(1, min(64, (1 << 21) // len(parts)))
    for first in range(0, len(parts), batch):
        budget -= tree.query(parts[first:first + batch]).shape[1]
        if budget < 0:
            return False
    return True


def obstacle_union(shapes):
    """Dissolve disconnected groups separately for large, sparse obstacle masks."""
    if shapely.geos_version >= (3, 12, 0):
        # Tile-wide collections hide the gaps between individual buildings.
        # Retain both polygon holes and collapsed lines from building repairs.
        parts = simple_parts(shapes)
        if len(parts) >= 512 and not np.any(shapely.get_precision(parts)) and _sparse_envelopes(parts):
            with suppress(shapely.errors.GEOSException):
                return shapely.disjoint_subset_union_all(parts)
    return shapely.union_all(shapes)


def valid_parts(parts):
    """Certify short shells in batches and send all uncertain parts to GEOS."""
    kernel = simple_ring_kernel.get()
    if kernel is None or not 4096 <= len(parts) <= 1 << 20:
        return shapely.is_valid(parts)
    sizes = shapely.get_num_coordinates(parts)
    single = (shapely.get_type_id(parts) == shapely.GeometryType.POLYGON) & (shapely.get_num_interior_rings(parts) == 0)
    rows = np.flatnonzero(single & (sizes >= 4) & (sizes <= 33))
    if len(rows) < 4096 or sizes[rows].sum() > 1 << 22:
        return shapely.is_valid(parts)
    xy = shapely.get_coordinates(parts[rows])
    if not np.all(np.abs(xy) <= 1e7):
        return shapely.is_valid(parts)
    offsets = np.empty(len(rows) + 1, dtype=np.int32)
    offsets[0] = 0
    sizes[rows].cumsum(out=offsets[1:])
    valid = np.zeros(len(parts), dtype=bool)
    valid[rows] = kernel(xy, offsets)
    check = ~valid
    valid[check] = shapely.is_valid(parts[check])
    return valid


def individual_polygons(geometries):
    """Repair each footprint independently, preserving holes and source ownership."""
    parts, owners = shapely.get_parts(geometries, return_index=True)
    invalid = ~valid_parts(parts)
    if invalid.any():
        parts[invalid] = shapely.make_valid(parts[invalid])
        # A single repair can split into multiple polygons and collapsed
        # lines. Expand only collections, leaving unrelated footprints in place.
        for _ in range(2):
            grouped = shapely.get_type_id(parts) >= shapely.GeometryType.MULTIPOINT
            if not grouped.any():
                break
            children = shapely.get_parts(parts[grouped])
            counts = shapely.get_num_geometries(parts)
            parent = np.repeat(np.arange(len(parts)), counts)
            parts, owners = parts[parent], owners[parent]
            parts[grouped[parent]] = children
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
