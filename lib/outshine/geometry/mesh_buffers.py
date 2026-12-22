"""Accumulate indexed surface geometry by material."""

from contextvars import ContextVar
from typing import NamedTuple

import numpy as np
import shapely

BOUNDARY_TOLERANCE_M = 1e-6

row_leaders = ContextVar("row_leaders", default=None)


def face_polygons(xy):
    """Build one XY polygon per face in source order, without temporary rings."""
    if len(xy) < 512 or xy.shape[1:] not in ((3, 2), (4, 2)):
        return shapely.polygons(xy)
    shells = np.arange(len(xy) + 1)
    return shapely.from_ragged_array(
        shapely.GeometryType.POLYGON,
        np.ascontiguousarray(xy, dtype=float).reshape(-1, 2),
        (xy.shape[1] * shells, shells),
    )


class SurfaceDraw(NamedTuple):
    material: str
    vertices: np.ndarray
    faces: np.ndarray
    blend: np.ndarray | None = None
    pavement: tuple[float, float] | None = None
    normals: np.ndarray | None = None


class MeshBuffers(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.surface_blends = {}

    def add(self, name, vertices, faces):
        points, triangles = self.setdefault(name, ([], []))
        vertices = np.asarray(vertices)
        faces = np.asarray(faces) + len(points)
        if isinstance(points, np.ndarray):
            self[name] = (
                _append_rows(points, vertices),
                _append_rows(np.asarray(triangles), faces),
            )
            return
        triangles.extend(faces.tolist())
        points.extend(vertices.tolist())

    def pack(self):
        for name, (vertices, faces) in self.items():
            self[name] = np.asarray(vertices), np.asarray(faces)


class GrowingMeshBuffers(MeshBuffers):
    """Accumulate large scenes in contiguous arrays, exposing only populated rows."""

    def __init__(self):
        super().__init__()
        self._storage = {}

    def add(self, name, vertices, faces):
        if self._storage is None:
            return super().add(name, vertices, faces)
        current = self.get(name)
        previous, points, triangles = self._storage.get(name, (None, None, None))
        # A grade fit or an opening can replace either array between appends.
        if current is not previous:
            self._storage.pop(name, None)
            if current is not None and isinstance(current[0], np.ndarray) and (
                current[0].dtype != float or np.asarray(current[1]).dtype != np.intp
            ):
                return super().add(name, vertices, faces)
            points = triangles = None
        old_v, old_f = current if current is not None else ((), ())
        vertices = np.asarray(vertices, dtype=float)
        faces = np.asarray(faces, dtype=np.intp) + len(old_v)
        points, v = _grow_rows(points, old_v, vertices)
        triangles, f = _grow_rows(triangles, old_f, faces)
        self[name] = result = (v, f)
        self._storage[name] = result, points, triangles

    def pack(self):
        # Sliced arrays retain the full allocation for the lifetime of the scene.
        if self._storage is not None:
            for name, (views, points, triangles) in self._storage.items():
                if self.get(name) is views:
                    v, f = views
                    self[name] = (
                        v.copy() if points is not None and len(v) < len(points) else v,
                        f.copy() if triangles is not None and len(f) < len(triangles) else f,
                    )
            self._storage = None
        super().pack()


def _grow_rows(storage, rows, added):
    size = len(rows) + len(added)
    if not size:
        return None, np.empty(0, dtype=added.dtype)
    if storage is None or size > len(storage):
        shape = added.shape[1:] if len(added) else np.shape(rows)[1:]
        storage = np.empty((max(size, 2 * len(rows), 16), *shape), dtype=added.dtype)
        if len(rows):
            storage[:len(rows)] = rows
    if len(added):
        storage[len(rows):size] = added
    return storage, storage[:size]


def combine_meshes(parts):
    """Join indexed pieces in source order without expanding their rows into lists."""
    vertices, triangles = zip(*parts, strict=True)
    offsets = np.cumsum([0, *(len(chunk) for chunk in vertices[:-1])])
    faces = np.concatenate(
        [f + offset for f, offset in zip(triangles, offsets, strict=True)]
    )
    return np.concatenate(vertices), faces


def _append_rows(rows, added):
    if not len(added):
        return rows
    if not len(rows):
        return added.copy()
    return np.concatenate((rows, added))


def cap_coordinates(polygon):
    """Read counterclockwise triangle rings in bulk, dropping each closing point."""
    triangles = shapely.get_parts(shapely.constrained_delaunay_triangles(polygon))
    rings = shapely.get_coordinates(shapely.orient_polygons(triangles))
    return rings.reshape(-1, 4, 2)[:, :3].reshape(-1, 2)


def add_polygon_cap(meshes, name, polygon, elevation, *, underside=False):
    xy = cap_coordinates(polygon)
    if not len(xy):
        return
    z = np.broadcast_to(elevation(xy), len(xy))
    faces = np.arange(len(xy)).reshape(-1, 3)
    meshes.add(name, np.column_stack((xy, z)), faces[:, ::-1] if underside else faces)


def boundary_edge_mask(edges, boundary):
    """Test full edges against a shared rim or one rim per edge."""
    xy = edges[:, :, :2]
    shapely.prepare(boundary)
    midpoint = shapely.dwithin(boundary, shapely.points(xy.mean(axis=1)), BOUNDARY_TOLERANCE_M)
    rims = boundary[midpoint, None] if isinstance(boundary, np.ndarray) else boundary
    endpoints = shapely.dwithin(rims, shapely.points(xy[midpoint]), BOUNDARY_TOLERANCE_M)
    midpoint[midpoint] = endpoints.all(axis=1)
    return midpoint


def boundary_edges(edges, boundary):
    return edges[boundary_edge_mask(edges, boundary)]


def vertical_faces(meshes, name, edges, heights):
    if len(edges):
        other = edges.copy()
        other[:, :, 2] = heights
        open_ends = other[:, :, 2] != edges[:, :, 2]
        if not open_ends.any():
            return
        walls = np.concatenate((edges, other), axis=1).reshape(-1, 3)
        faces = np.arange(len(edges))[:, None] * 4 + [0, 2, 1, 1, 2, 3]
        meshes.add(name, walls, faces.reshape(-1, 3)[open_ends.ravel()])


def compact_mesh(vertices, faces, *, copy=True):
    """Keep referenced vertices in their original index order."""
    # Bound scratch space for small cuts drawn from a large terrain grid.
    if len(vertices) > 4 * faces.size:
        used, inverse = np.unique(faces, return_inverse=True)
        return vertices[used], inverse.reshape(faces.shape)
    referenced = np.zeros(len(vertices), dtype=bool)
    referenced[faces] = True
    if referenced.all() and faces.min(initial=0) >= 0:
        if not copy:
            return vertices, faces
        return vertices.copy(), faces.astype(np.intp)
    used = np.flatnonzero(referenced)
    remap = np.empty(len(vertices), dtype=np.intp)
    remap[used] = np.arange(len(used))
    return vertices[used], remap[faces]


def grouped_rows(labels):
    """Yield integer labels in ascending order and their rows in input order."""
    if not len(labels):
        return
    # A tile can contain thousands of distinct water surfaces. Sort once
    # instead of scanning every face or bank vertex for every surface.
    order = np.argsort(labels, kind="stable")
    keys = labels[order]
    start = 0
    for end in np.flatnonzero(keys[1:] != keys[:-1]) + 1:
        yield keys[start], order[start:end]
        start = end
    yield keys[start], order[start:]


def grouped_positions(points, *, sorted_rows):
    """Find exact first occurrences on compute devices, if available."""
    kernel = row_leaders.get()
    if kernel is None or len(points) < 65536:
        return None
    leaders = kernel(points)
    if leaders is None:
        return None
    first = np.flatnonzero(leaders == np.arange(len(points), dtype=np.uint32))
    if len(first) == len(points) and not sorted_rows:
        return first, first
    if sorted_rows:
        unique = points[first]
        first = first[np.lexsort(unique.T[::-1])]
    index = np.empty(len(points), dtype=np.intp)
    index[first] = np.arange(len(first))
    return first, index[leaders]


def _hashed_positions(keys):
    # Sort a single spatial hash when only row equality matters and
    # verify all ties before merging, including at signed integer overflow.
    x, y, z = keys.T
    code = (x * 73856093) ^ (y * 19349663) ^ (z * 83492791)
    order = np.argsort(code)
    sorted_code = code[order]
    same = sorted_code[1:] == sorted_code[:-1]
    tied = np.zeros(len(keys), dtype=bool)
    tied[1:] = same
    tied[:-1] |= same
    rows = order[tied]
    del code, order, sorted_code
    if not len(rows):
        indices = np.arange(len(keys))
        return indices, indices
    starts = np.flatnonzero(np.r_[True, ~same][tied])
    leaders = np.minimum.reduceat(rows, starts)
    first = np.repeat(leaders, np.diff(np.r_[starts, len(rows)]))
    if np.any((x[rows] != x[first]) | (y[rows] != y[first]) | (z[rows] != z[first])):
        return None

    # Compact in mesh order so adjacent faces retain nearby indices.
    keep = np.ones(len(keys), dtype=bool)
    keep[rows] = False
    keep[leaders] = True
    index = np.cumsum(keep) - 1
    index[rows] = index[first]
    return np.flatnonzero(keep), index


def ordered_rows(points):
    """Return the first occurrence and sorted group number for each row."""
    return unique_rows(points, sorted_rows=True)


def unique_rows(points, *, sorted_rows=False):
    """Return the first row of each group and the mapping back to input order."""
    grouped = grouped_positions(points, sorted_rows=sorted_rows)
    if grouped is not None:
        return grouped
    if not sorted_rows and len(points) >= 8192 and points.shape[1] == 3:
        if points.dtype == np.int64:
            grouped = _hashed_positions(points)
        elif points.dtype == np.float64 and np.isfinite(points).all():
            # Normalize signed zeros before comparing all coordinate bits.
            grouped = _hashed_positions((points + 0.).view(np.int64))
        if grouped is not None:
            return grouped
    order = np.lexsort(points.T[::-1])
    start = np.zeros(len(points), dtype=bool)
    start[:1] = True
    for column in points.T:
        values = column[order]
        start[1:] |= values[1:] != values[:-1]
    inverse = np.empty_like(order)
    inverse[order] = np.cumsum(start) - 1
    first = order[start]
    if not sorted_rows:
        # Match the first-occurrence numbering of the compute path.
        keep = np.zeros(len(points), dtype=bool)
        keep[first] = True
        inverse = (keep.cumsum() - 1)[first][inverse]
        first = np.flatnonzero(keep)
    return first, inverse


def index_triangles(vertices, triangles, *, sorted_rows=True):
    """Weld referenced vertices in coordinate order or first occurrence order."""
    vertices = np.asarray(vertices)
    width = vertices.shape[1] if vertices.ndim == 2 else 3
    if len(vertices) < triangles.size:
        points, faces = compact_mesh(vertices, triangles, copy=False)
    else:
        points, faces = vertices[triangles].reshape(-1, width), None
    if points.dtype.kind == "f" and not np.isfinite(points).all():
        # NaN occurrences must keep NumPy's individual corner indices.
        if faces is not None:
            points = points[faces].reshape(-1, width)
            faces = None
        if sorted_rows:
            visible, indices = np.unique(points, axis=0, return_inverse=True)
            return visible, indices.reshape(triangles.shape)
    first, inverse = unique_rows(points, sorted_rows=sorted_rows)
    indices = inverse[faces] if faces is not None else inverse.reshape(triangles.shape)
    return points[first], indices


def weld_triangle_corners(corners, tolerance):
    keys = np.rint(corners / tolerance).astype(np.int64)
    first, indices = ordered_rows(keys)
    return corners[first], indices.reshape(-1, 3)
