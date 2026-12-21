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


def fitted_perimeter_minima(a, b, parent, low, ground):
    """Find every ground contact for the wall bases of a regional tile."""
    ground = [(np.asarray(v), np.asarray(f)) for v, f in ground if len(f)]
    grid = segment_grid.get()
    if (
        grid is not None and 512 <= len(a) <= 500000
        and 8192 <= sum(len(f) * (f.shape[1] - 2) for _, f in ground) <= 500000
        and a.dtype == b.dtype == np.float64 and np.isfinite(a).all() and np.isfinite(b).all()
        and all(v.dtype == np.float64 and v.shape[1] == 3 for v, _ in ground)
    ):
        panels = np.concatenate([
            v[f if f.shape[1] == 3 else terrain_triangles(f)] for v, f in ground
        ])
        if np.isfinite(panels).all():
            # One triangle can lower several buildings. Keep all wall IDs,
            # including uncertain contacts for the exact clip below.
            with grid(np.column_stack((a, b))) as search:
                pairs = search(np.ascontiguousarray(panels[:, :, :2]), all_faces=True)
            if pairs is not None:
                return perimeter_minima(a, b, parent, low, panels, pairs=pairs)
        del panels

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


def perimeter_minima(a, b, parent, low, xyz, *, pairs=None):
    """Lower each wall base to the minimum of its clipped terrain segments."""
    levels = low.copy()
    for hits, edges in _wall_pairs(a, b, xyz, pairs):
        panels = xyz[hits]
        minimum = panels[:, :, 2].min(axis=1)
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
    first = triangle_weights(xy, a[edges])
    last = triangle_weights(xy, b[edges])
    # Each barycentric coordinate is affine along the wall. Its zero
    # clips one end of the interval. Height is affine on the remainder.
    slope = last - first
    crossing = np.divide(-first, slope, out=np.zeros_like(first), where=slope != 0)
    enter = np.max(crossing, axis=1, where=slope > 0, initial=0.0)
    leave = np.min(crossing, axis=1, where=slope < 0, initial=1.0)
    keep = (enter <= leave) & ~np.any((slope == 0) & (first < 0), axis=1)
    # Recheck nearly tangent segments where rounding can reverse a clip
    # interval or put a collinear wall just outside the triangle.
    eps = 32 * np.finfo(float).eps
    uncertain = (np.abs(enter - leave) <= eps) | np.any(
        (np.abs(slope) <= eps) & (np.abs(first) <= eps), axis=1
    )
    z = faces[:, :, 2]
    base = z[:, 0] + np.einsum("ij,ij->i", first[:, 1:], z[:, 1:] - z[:, :1])
    rise = np.einsum("ij,ij->i", slope[:, 1:], z[:, 1:] - z[:, :1])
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
        self.index = shapely.STRtree(shapely.polygons(xyz[valid, :, :2]))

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
        hits = self.index.query(strip, "intersects")
        hits = hits[self.maximum[hits] + clearance > bottom]
        if not len(hits):
            return None
        xy, owners, heights = self._intersection_heights(strip, hits)
        if not len(owners):
            return None
        u = np.clip((xy - a) @ axis, 0, length)
        profile = np.column_stack((u, heights + clearance))
        cuts = []
        for points in np.split(profile, np.flatnonzero(np.diff(owners)) + 1):
            if points[:, 1].max() <= bottom:
                continue
            start, stop = points[:, 0].min(), points[:, 0].max()
            if stop - start < 1e-8:
                continue
            support = np.vstack((points, [start, bottom - 1], [stop, bottom - 1]))
            cuts.append(shapely.MultiPoint(support).convex_hull)
        if not cuts:
            return None
        return shapely.union_all(cuts).intersection(shapely.box(0, bottom, length, top))
