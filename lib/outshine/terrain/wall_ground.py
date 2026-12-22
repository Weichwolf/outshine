"""Intersect fitted terrain with wall footings, floors and openings."""

import numpy as np
import shapely

from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.segment_crossings import segment_grid
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    FACE_SCAN_BATCH,
    triangle_weights,
)
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    terrain_triangles,
)

# The ribbon includes both the recess behind the wall and the projecting sill.
OPENING_DEPTH_M = 0.18
GROUND_GAP_M = 0.012


def footing_meshes(a, b, ground):
    """Reject terrain outside all projected wall boxes before exact clipping."""
    # Mark every cell touched by a wall box with a 2D difference array.
    # The subsequent prefix sums let long triangles query a whole box at once.
    origin = np.minimum(a.min(axis=0), b.min(axis=0))
    extent = np.maximum(a.max(axis=0), b.max(axis=0)) - origin
    side = int(np.clip(4 * np.sqrt(len(a)), 32, 512))
    scale = side / np.maximum(extent, 1e-6)

    def cell(points):
        return np.clip((points - origin) * scale + 1, 0, side + 2).astype(np.intp)

    p, q = cell(a), cell(b)
    left, bottom = np.minimum(p, q).T
    right, top = np.maximum(p, q).T + 1
    delta = np.zeros((side + 4, side + 4), dtype=np.int32)
    for x, y, sign in ((left, bottom, 1), (left, top, -1), (right, bottom, -1), (right, top, 1)):
        np.add.at(delta, (x, y), sign)
    occupied = delta.cumsum(axis=0).cumsum(axis=1) > 0
    sums = np.pad(occupied, ((1, 0), (1, 0))).cumsum(axis=0).cumsum(axis=1)
    for vertices, faces in ground:
        if not len(faces):
            continue
        vertices, faces = np.asarray(vertices), np.asarray(faces)
        if faces.shape[1] == 4:
            faces = terrain_triangles(faces)
        # Zero is an empty sentinel below the first occupied row or column.
        x, y = cell(vertices[:, :2]).T
        i, j, k = faces.T
        west = np.minimum(np.minimum(x[i], x[j]), x[k])
        east = np.maximum(np.maximum(x[i], x[j]), x[k]) + 1
        south = np.minimum(np.minimum(y[i], y[j]), y[k])
        north = np.maximum(np.maximum(y[i], y[j]), y[k]) + 1
        count = sums[east, north] - sums[west, north] - sums[east, south] + sums[west, south]
        yield vertices, faces[count > 0]


def footing_triangles(a, b, ground):
    for vertices, faces in footing_meshes(a, b, ground):
        yield vertices[faces]


def _footing_panels(ground, count):
    # Indexed XY costs 16 bytes per vertex plus 12 per triangle. Keep sparse
    # crops and mesh-local negative indices on the expanded NumPy path.
    if sum(len(v) for v, _ in ground) > 2 * count or not all(
        f.dtype.kind in "iu" and f.min() >= 0 and f.max() < len(v) for v, f in ground
    ):
        return np.concatenate([
            v[f if f.shape[1] == 3 else terrain_triangles(f)] for v, f in ground
        ]), None

    # At most two vertices per triangle and 500,000 triangles. Check each
    # mesh before shifting its local indices into the combined vertex array.
    triangles = np.empty((count, 3), dtype=np.uint32)
    start = offset = 0
    for vertices, faces in ground:
        if faces.shape[1] == 4:
            faces = terrain_triangles(faces)
        end = start + len(faces)
        triangles[start:end] = faces
        triangles[start:end] += offset
        start, offset = end, offset + len(vertices)
    return np.concatenate([v for v, _ in ground]), triangles


def fitted_perimeter_minima(a, b, parent, low, ground):
    """Find every ground contact for the wall bases of a regional tile."""
    ground = [(np.asarray(v), np.asarray(f)) for v, f in ground if len(f)]
    grid = segment_grid.get()
    count = sum(len(f) * (f.shape[1] - 2) for _, f in ground)
    if (
        grid is not None and 512 <= len(a) <= 500000 and 8192 <= count <= 500000
        and a.dtype == b.dtype == np.float64 and np.isfinite(a).all() and np.isfinite(b).all()
        and all(v.dtype == np.float64 and v.shape[1] == 3 and f.shape[1] in (3, 4) for v, f in ground)
    ):
        xyz, indices = _footing_panels(ground, count)
        if np.isfinite(xyz).all():
            # A triangle can lower several buildings. Keep every wall ID
            # and expand only the candidate triangles during exact clipping.
            with grid(np.column_stack((a, b))) as search:
                pairs = search(np.ascontiguousarray(xyz[..., :2]), all_faces=True, triangles=indices)
            if pairs is not None:
                return perimeter_minima(a, b, parent, low, xyz, pairs=pairs, triangles=indices)
        del xyz, indices

    triangles = list(footing_triangles(a, b, ground))
    if not triangles:
        return low.copy()
    return perimeter_minima(a, b, parent, low, np.concatenate(triangles))


def _wall_pairs(a, b, panels, pairs):
    if pairs is not None:
        for i in range(0, pairs.shape[1], FACE_SCAN_BATCH):
            yield pairs[:, i:i + FACE_SCAN_BATCH]
        return
    walls = shapely.linestrings(np.stack((a, b), axis=1))
    index = shapely.STRtree(walls)
    for start in range(0, len(panels), FACE_SCAN_BATCH):
        # The broad phase only needs the bounds of the three projected vertices.
        bounds = shapely.linestrings(panels[start : start + FACE_SCAN_BATCH, :, :2])
        pairs = index.query(bounds)
        pairs[0] += start
        for i in range(0, pairs.shape[1], FACE_SCAN_BATCH):
            yield pairs[:, i:i + FACE_SCAN_BATCH]


def perimeter_minima(a, b, parent, low, xyz, *, pairs=None, triangles=None):
    """Lower each wall base to the minimum of its clipped terrain segments."""
    levels = low.copy()
    for hits, edges in _wall_pairs(a, b, xyz, pairs):
        panels = xyz.take(hits if triangles is None else triangles.take(hits, axis=0), axis=0)
        z = panels[:, :, 2].T
        minimum = np.minimum(np.minimum(z[0], z[1]), z[2])
        u = panels[:, 1, :2] - panels[:, 0, :2]
        v = panels[:, 2, :2] - panels[:, 0, :2]
        possible = np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]) > 1e-10
        possible &= minimum < levels[parent[edges]]
        if not possible.any():
            continue
        edges = edges[possible]
        bottom = _segment_minima(a, b, edges, panels[possible])
        np.minimum.at(levels, parent[edges], np.maximum(bottom, minimum[possible]))
    return levels


def _segment_minima(a, b, edges, faces):
    xy = faces[:, :, :2]
    # The two wall ends use the same triangle basis and determinant.
    # Keep each coordinate contiguous across the entire batch.
    origin, east, north = xy.transpose(1, 2, 0).copy()
    east -= origin
    north -= origin
    det = east[0] * north[1] - east[1] * north[0]

    def weights(points):
        x, y = points[edges].T - origin
        beta = (x * north[1] - y * north[0]) / det
        gamma = (east[0] * y - east[1] * x) / det
        return np.array((1 - beta - gamma, beta, gamma))

    first = weights(a)
    slope = weights(b) - first
    # Each barycentric coordinate is affine along the wall. Its zero
    # clips one end of the interval. Height is affine on the remainder.
    crossing = np.divide(-first, slope, out=np.zeros_like(first), where=slope != 0)
    enter = np.max(crossing, axis=0, where=slope > 0, initial=0.0)
    leave = np.min(crossing, axis=0, where=slope < 0, initial=1.0)
    keep = (enter <= leave) & ~np.any((slope == 0) & (first < 0), axis=0)
    # Recheck nearly tangent segments where rounding can reverse a clip
    # interval or put a collinear wall just outside the triangle.
    eps = 32 * np.finfo(float).eps
    uncertain = (np.abs(enter - leave) <= eps) | np.any(
        (np.abs(slope) <= eps) & (np.abs(first) <= eps), axis=0
    )
    z = faces[:, :, 2]
    dz = z[:, 1:] - z[:, :1]
    base = z[:, 0] + np.einsum("ij,ij->i", first[1:].T, dz)
    rise = np.einsum("ij,ij->i", slope[1:].T, dz)
    bottom = base + np.where(rise > 0, enter, leave) * rise
    bottom[~keep | uncertain] = np.inf
    if uncertain.any():
        subset = np.flatnonzero(uncertain)
        walls = shapely.linestrings(np.stack((a[edges[subset]], b[edges[subset]]), axis=1))
        contact = shapely.intersection(walls, shapely.polygons(xy[subset]))
        points, owners = shapely.get_coordinates(contact, return_index=True)
        touched = subset[owners]
        weights = triangle_weights(xy[touched], points)
        np.minimum.at(bottom, touched, np.einsum("ij,ij->i", weights, z[touched]))
    return bottom


class WallGround:
    def __init__(self, surfaces):
        ground = [
            np.asarray(points)[np.asarray(faces)]
            for name, (points, faces) in surfaces.items()
            if name in (*SOIL_MATERIALS, *ROUTE_MATERIALS) and len(faces)
        ]
        self._index_triangles(np.concatenate(ground) if ground else np.empty((0, 3, 3)))

    @classmethod
    def cropped(cls, surfaces, bounds):
        return cls(
            {
                name: crop_triangles(np.asarray(points), np.asarray(faces), bounds)
                for name, (points, faces) in surfaces.items()
                if name in (*SOIL_MATERIALS, *ROUTE_MATERIALS) and len(faces)
            }
        )

    @classmethod
    def from_triangles(cls, xyz):
        ground = cls.__new__(cls)
        ground._index_triangles(xyz)
        return ground

    def _index_triangles(self, xyz):
        normals = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
        valid = np.abs(normals[:, 2]) > 1e-10
        self.origins = xyz[valid, 0]
        self.maximum = xyz[valid, :, 2].max(axis=1)
        self.slopes = -normals[valid, :2] / normals[valid, 2, None]
        xy = xyz[valid, :, :2]
        if len(xy) >= 512 and xy.shape[1] == 3:
            # Build one shell per triangle without intermediate LinearRing objects.
            shells = np.arange(len(xy) + 1)
            panels = shapely.from_ragged_array(
                shapely.GeometryType.POLYGON,
                np.ascontiguousarray(xy, dtype=float).reshape(-1, 2),
                (3 * shells, shells),
            )
        else:
            panels = shapely.polygons(xy)
        self.index = shapely.STRtree(panels)

    def _intersection_heights(self, shape, hits, *, tolerance=0.0):
        panels = self.index.geometries[hits]
        if tolerance:
            panels = shapely.buffer(panels, tolerance, quad_segs=16)
        pieces = shapely.intersection(panels, shape)
        xy, owners = shapely.get_coordinates(pieces, return_index=True)
        parents = hits[owners]
        origins = self.origins[parents]
        heights = origins[:, 2] + np.einsum(
            "ij,ij->i", xy - origins[:, :2], self.slopes[parents]
        )
        return xy, owners, heights

    def minimum(self, edge):
        hits = self.index.query(edge, "intersects")
        _, _, heights = self._intersection_heights(edge, hits)
        return float(heights.min(initial=np.inf))

    def _covers(self, shape, hits):
        return bool(len(hits)) and (
            shapely.union_all(self.index.geometries[hits])
            .buffer(CONTACT_TOLERANCE_M)
            .covers(shape)
        )

    def height_range(self, shape):
        hits = self.index.query(shape, "intersects")
        tolerance = 0.0
        if not self._covers(shape, hits):
            tolerance = CONTACT_TOLERANCE_M
            hits = self.index.query(shape, "dwithin", distance=tolerance)
            if not self._covers(shape, hits):
                return None
        _, _, heights = self._intersection_heights(shape, hits, tolerance=tolerance)
        return (float(heights.min()), float(heights.max())) if len(heights) else None

    def heights(self, points, *, tolerance=CONTACT_TOLERANCE_M):
        sites, faces = self.index.query(
            shapely.points(points), "dwithin", distance=tolerance
        )
        origins = self.origins[faces]
        levels = origins[:, 2] + np.einsum(
            "ij,ij->i", points[sites] - origins[:, :2], self.slopes[faces]
        )
        heights = np.full(len(points), -np.inf)
        np.maximum.at(heights, sites, levels)
        return heights

    def open_floor(
        self, footprint, origin, level, gradient, *, support_depth=None, cut_depth=0.0
    ):
        hits = self.index.query(footprint, "intersects")
        if support_depth is not None and not self._covers(footprint, hits):
            return None
        if not len(hits):
            return footprint
        xy, owners, heights = self._intersection_heights(footprint, hits)
        offset = heights - (level + (xy - origin) @ gradient)
        if np.any(offset > cut_depth + CONTACT_TOLERANCE_M):
            return None
        if support_depth is not None and np.any(offset < -support_depth):
            return None
        deviation = np.zeros(len(hits))
        np.maximum.at(deviation, owners, abs(offset))
        contact = self.index.geometries[hits[deviation <= CONTACT_TOLERANCE_M]]
        return (
            footprint.difference(shapely.union_all(contact))
            if len(contact)
            else footprint
        )

    def buried(self, a, b, bottom, top, *, clearance=GROUND_GAP_M):
        length = np.linalg.norm(b - a)
        if length < 0.01 or not len(self.index):
            return None
        axis = (b - a) / length
        across = axis[::-1] * [1, -1] * OPENING_DEPTH_M
        strip = shapely.Polygon([a + across, b + across, b - across, a - across])
        hits = self.index.query(strip)
        hits = hits[self.maximum[hits] + clearance > bottom]
        if not len(hits):
            return None
        shapely.prepare(strip)
        hits = hits[shapely.intersects(strip, self.index.geometries[hits])]
        if not len(hits):
            return None
        xy, owners, heights = self._intersection_heights(strip, hits)
        if not len(owners):
            return None
        u = np.clip((xy - a) @ axis, 0, length)
        z = heights + clearance
        # Each clipped panel contributes one contiguous run. Keep its own
        # lower corners so separate banks never bridge an exposed window.
        starts = np.r_[0, np.flatnonzero(owners[1:] != owners[:-1]) + 1]
        left = np.minimum.reduceat(u, starts)
        right = np.maximum.reduceat(u, starts)
        keep = (np.maximum.reduceat(z, starts) > bottom) & (right - left >= 1e-8)
        if not keep.any():
            return None
        sizes = np.diff(np.r_[starts, len(u)])
        selected = np.repeat(keep, sizes)
        sizes = sizes[keep]
        ends = (sizes + 2).cumsum()
        support = np.empty((ends[-1], 2))
        slots = np.arange(sizes.sum()) + 2 * np.repeat(np.arange(len(sizes)), sizes)
        support[slots, 0], support[slots, 1] = u[selected], z[selected]
        support[ends - 2, 0], support[ends - 1, 0] = left[keep], right[keep]
        support[ends - 2, 1] = support[ends - 1, 1] = bottom - 1
        # The convex hull depends only on coordinates. A line per run
        # avoids constructing a separate Point object at each contact.
        runs = shapely.from_ragged_array(shapely.GeometryType.LINESTRING, support, (np.r_[0, ends],))
        cuts = shapely.convex_hull(runs)
        return shapely.union_all(cuts).intersection(shapely.box(0, bottom, length, top))
