"""Interpolate clipped polygons on their source triangles."""

from contextvars import ContextVar

import numpy as np
import shapely

from outshine.geometry.cut_samples import CutSamples
from outshine.geometry.triangle_indices import sequential_faces

lift_kernel = ContextVar("lift_kernel", default=None)
triangle_kernel = ContextVar("triangle_kernel", default=None)


def height_on_triangles(xy, xyz):
    """Evaluate each nonvertical triangle at its own batch of planar points."""
    a = xyz[:, 0]
    n = np.cross(xyz[:, 1] - a, xyz[:, 2] - a)
    dz = -np.einsum("ijk,ik->ij", xy - a[:, None, :2], n[:, :2]) / n[:, 2, None]
    return a[:, 2, None] + dz


def triangulate_polygons(cells):
    """Return counterclockwise XY triangles and indices into the input sequence."""
    # Read the nested coordinates directly. Exploding the collections would
    # construct a separate GEOS polygon for every triangle before orienting it.
    groups = shapely.constrained_delaunay_triangles(cells)
    owner = np.repeat(np.arange(len(cells)), shapely.get_num_geometries(groups))
    if len(owner) >= 128:
        # GEOS usually emits clockwise triangles. Reverse their coordinates
        # directly without copying and reorienting the nested geometry.
        xy = shapely.get_coordinates(groups).reshape(-1, 4, 2)
        a, b, c = xy[:, :3].transpose(1, 2, 0)
        u, v = b - a, c - a
        guard = 16 * np.finfo(float).eps * max(1., abs(u).max(), abs(v).max()) ** 2
        if np.all(_cross(u, v) < -guard):
            return xy[:, [0, 2, 1]], owner
    xy = shapely.get_coordinates(shapely.orient_polygons(groups)).reshape(-1, 4, 2)
    return xy[:, :3], owner


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _squared(v):
    return v[0] ** 2 + v[1] ** 2


def simple_quads(q):
    """Choose the diagonal and ear order for unambiguous clockwise rings."""
    # Keep each axis contiguous across the batch for the repeated predicates.
    a, b, c, d = q.transpose(1, 2, 0).copy()

    edges = (b - a, c - b, d - c, a - d)
    scale = np.maximum.reduce([_squared(edge) for edge in edges])
    turns = np.array([_cross(edges[i - 1], edge) for i, edge in enumerate(edges)])
    tolerance = 1e-10 * scale
    convex = np.maximum.reduce(turns) < -tolerance
    # With exactly one reflex vertex the only interior diagonal joins it
    # to the opposite corner. GEOS skips ear 012 if corner 1 or 3 is reflex.
    reflex = turns > tolerance
    concave = (reflex.sum(axis=0) == 1) & (np.sum(turns < -tolerance, axis=0) == 3)
    # Incircle determinant relative to the last vertex. Leave nearly cyclic
    # rings to GEOS so ties keep the reference diagonal and triangle order.
    a, b, c = a - d, b - d, c - d
    circle = _squared(a) * _cross(b, c) + _squared(b) * _cross(c, a) + _squared(c) * _cross(a, b)
    simple = convex & (abs(circle) > 1e-10 * scale**2)
    first = (simple & (circle > 0)) | (concave & (reflex[0] | reflex[2]))
    return simple | concave, first, concave


def _simple_pentagons(points):
    """Follow the initial ears and their Delaunay flips on clockwise rings."""
    xy = points.transpose(1, 2, 0).copy()
    scale = _squared(np.ptp(xy, axis=0))
    valid = np.ones(len(points), dtype=bool)
    flip = []
    turns, diagonals = [], []
    for i in range(5):
        a, b, c, d = (xy[j % 5] for j in range(i, i + 4))
        a, b, c = a - d, b - d, c - d
        ab, bc, ca = _cross(a, b), _cross(b, c), _cross(c, a)
        # Across five rotations these determinants test all ten triples.
        valid &= np.minimum(abs(ab), abs(bc)) > 1e-10 * scale
        turns.append(bc < 0)
        diagonals.append(ab < 0)
        circle = _squared(a) * bc + _squared(b) * ca + _squared(c) * ab
        valid &= abs(circle) > 1e-10 * scale**2
        flip.append(circle > 0)
    # The first two ears 012 and 234 leave 402. All three triangles must
    # be clockwise. Around vertex 2 the rays 3,4,0,1 must not wrap a full
    # turn: after 230 passes a half-turn, 231 must still be past it.
    valid &= turns[4] & turns[1] & diagonals[4]
    valid &= diagonals[2] | ~turns[0]
    # Test diagonal 02 against 14 first.
    # Retain corner rotations after each flip, including the last triangle.
    ac, bd, ce, da, eb = flip
    keep_ac = np.where(ce, 0, np.where(ac, 1, 2))
    flip_ac = np.where(bd, np.where(da, 5, 4), 3)
    choice = np.where(eb, flip_ac, keep_ac)
    corners = np.array([
        [0, 2, 1, 2, 4, 3, 4, 2, 0],
        [0, 2, 1, 0, 4, 3, 3, 2, 0],
        [3, 2, 1, 0, 4, 3, 1, 0, 3],
        [4, 2, 1, 2, 4, 3, 1, 0, 4],
        [3, 2, 1, 1, 4, 3, 1, 0, 4],
        [3, 2, 1, 0, 4, 3, 3, 1, 0],
    ])
    rows = np.flatnonzero(valid)
    return rows, points[rows[:, None], corners[choice[rows]]].reshape(-1, 3, 3, 2)


def _cut_triangles(cells):
    """Triangulate simple cut rings in parallel, retaining input and ear order."""
    kernel = triangle_kernel.get()
    if kernel is None or not 128 <= len(cells) <= 1 << 19:
        return _cell_triangles(cells)
    # Closed rings include one repeated point beyond the shader's 5–16 corners.
    size = shapely.get_num_coordinates(cells)
    rows = np.flatnonzero((size >= 6) & (size <= 17) & (shapely.get_num_interior_rings(cells) == 0))
    if len(rows) < 128:
        return _cell_triangles(cells)
    points = shapely.get_coordinates(cells[rows])
    offsets = np.empty(len(rows) + 1, dtype=np.int32)
    offsets[0] = 0
    np.cumsum(size[rows], out=offsets[1:])
    indices = kernel(points, offsets)
    # Each closed n-gon reserves n-2 triangles. A negative first index
    # defers the entire polygon, including ties in the Delaunay test.
    capacity = size[rows] - 3
    accepted = indices[offsets[:-1] - 3 * np.arange(len(rows)), 0] >= 0
    if len(rows) == len(cells) and accepted.all():
        return points[indices], np.repeat(rows, capacity)
    counts = np.zeros(len(cells), dtype=np.intp)
    counts[rows[accepted]] = capacity[accepted]
    deferred = counts == 0
    extra, parents = _cell_triangles(cells[deferred])
    counts[deferred] = np.bincount(parents, minlength=deferred.sum())
    owner = np.repeat(np.arange(len(cells)), counts)
    xy = np.empty((len(owner), 3, 2))
    slow = deferred[owner]
    xy[slow] = extra
    xy[~slow] = points[indices[np.repeat(accepted, capacity)]]
    return xy, owner


def _cell_triangles(cells):
    """Batch simple polygonized faces and scatter all results in parent order."""
    if len(cells) < 128:
        return triangulate_polygons(cells)
    cells = np.asarray(cells)
    size = shapely.get_num_coordinates(cells)
    polygon = shapely.get_type_id(cells) == shapely.GeometryType.POLYGON
    triangles = np.flatnonzero(polygon & (size == 4))
    quads = np.flatnonzero(polygon & (size == 5))
    pentagons = np.flatnonzero(polygon & (size == 6))
    if len(triangles) + len(quads) + len(pentagons) < len(cells) // 2:
        return triangulate_polygons(cells)

    t = shapely.get_coordinates(cells[triangles]).reshape(-1, 4, 2)[:, :3]
    a, b, c = t.transpose(1, 2, 0)
    clockwise = _cross(b - a, c - a) < 0
    triangles = triangles[clockwise]
    q = shapely.get_coordinates(cells[quads]).reshape(-1, 5, 2)[:, :4]
    simple, first, concave = simple_quads(q)

    counts = np.zeros(len(cells), dtype=np.intp)
    counts[triangles] = 1
    counts[quads[simple]] = 2
    fans = None
    if len(pentagons) >= 128:
        points = shapely.get_coordinates(cells[pentagons]).reshape(-1, 6, 2)[:, :5]
        rows, fans = _simple_pentagons(points)
        counts[pentagons[rows]] = 3
    fallback = counts == 0
    other, parents = triangulate_polygons(cells[fallback])
    counts[fallback] = np.bincount(parents, minlength=fallback.sum())
    owner = np.repeat(np.arange(len(cells)), counts)
    start = counts.cumsum() - counts
    xy = np.empty((len(owner), 3, 2))
    xy[start[triangles]] = t[clockwise][:, [0, 2, 1]]
    # Match the reference ear order, including the rotation after a flip.
    for mask, corners in (
        (first, [0, 2, 1, 2, 0, 3]),
        (~first & ~concave, [3, 2, 1, 1, 0, 3]),
        (~first & concave, [1, 3, 2, 3, 1, 0]),
    ):
        selected = simple & mask
        slots = start[quads[selected]]
        xy[slots[:, None] + [0, 1]] = q[selected][:, corners].reshape(-1, 2, 3, 2)
    if fans is not None:
        xy[start[pentagons[rows], None] + [0, 1, 2]] = fans
    xy[fallback[owner]] = other
    return xy, owner


def project_triangles(cells, ground, *, corner_tolerance=0.0):
    """Lift each clipped cell to its own source triangle in a local XY frame.

    Constrained triangulation visits polygon members of mixed collections,
    ignoring point and line contacts. Each output corner inherits height
    and any additional affine fields from the same parent. Faces wind
    counterclockwise in XY, independently of the source winding.
    """
    vertices, _ = _project(cells, ground, corner_tolerance)
    return vertices, np.arange(len(vertices)).reshape(-1, 3)


def project_groups(cells, ground, counts, *, corner_tolerance=0.0, rows=None):
    """Lift consecutive cell groups together, with independent face indices."""
    vertices, owner = _project(cells, ground, corner_tolerance, rows)
    # A polygon can emit several triangles or none. Use the source rows
    # rather than the number of triangles to preserve empty groups.
    start = 0
    for end in 3 * np.searchsorted(owner, np.cumsum(counts)):
        yield vertices[start:end], sequential_faces((end - start) // 3)
        start = end


def _project(cells, ground, corner_tolerance, rows=None):
    if isinstance(cells, CutSamples):
        xy, owner = cells.triangulate(rows, _cut_triangles)
    else:
        xy, owner = _cell_triangles(cells if rows is None else cells[rows])
    fields = ground.shape[2]
    vertices = np.empty((len(owner), 3, fields), dtype=np.result_type(xy, ground))
    lift = lift_kernel.get()
    if (
        lift is not None and 4096 <= len(owner) <= 1 << 20 and len(ground) <= 1 << 20
        and ground.shape[1:] == (3, 3) and xy.dtype == ground.dtype == np.float64
        and owner.min() >= 0 and owner.max() < len(ground)
    ):
        lift(vertices, xy, ground, owner, corner_tolerance)
        return vertices.reshape(-1, fields), owner
    # Bound temporary plane and snap arrays independently of the tile size.
    for start in range(0, len(owner), 8192):
        batch = slice(start, start + 8192)
        ids = owner[batch]
        parent = ground.take(ids, axis=0) if ground.flags.c_contiguous else ground[ids]
        _lift(vertices[batch], xy[batch], parent, corner_tolerance)
    return vertices.reshape(-1, fields), owner


def _lift(vertices, xy, xyz, tolerance):
    # Share the planar offsets and denominator across all affine fields.
    a, b, c = xyz.transpose(1, 2, 0).copy()
    u, v = b - a, c - a
    x, y = xy.transpose(2, 1, 0).copy()
    dx, dy = x - a[0], y - a[1]
    nz = _cross(u, v)
    values = [x, y]
    for field in range(2, len(a)):
        nx = u[1] * v[field] - u[field] * v[1]
        ny = u[field] * v[0] - u[0] * v[field]
        values.append(a[field] + (-(dx * nx + dy * ny) / nz))

    if tolerance:
        # Restore only unambiguous corners, before interleaving the fields.
        # The first corner shares its offsets with the plane calculation.
        matches = (
            (abs(dx) <= tolerance) & (abs(dy) <= tolerance),
            (abs(x - b[0]) <= tolerance) & (abs(y - b[1]) <= tolerance),
            (abs(x - c[0]) <= tolerance) & (abs(y - c[1]) <= tolerance),
        )
        unique = (matches[0].astype(np.uint8) + matches[1] + matches[2]) == 1
        for point, match in zip((a, b, c), matches, strict=True):
            use = unique & match
            for i, field in enumerate(values):
                values[i] = np.where(use, point[i], field)
    for i, field in enumerate(values):
        vertices[..., i] = field.T
