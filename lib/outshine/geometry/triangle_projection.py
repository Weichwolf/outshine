"""Interpolate clipped polygons on their source triangles."""

import numpy as np
import shapely


def height_on_triangles(xy, xyz):
    """Evaluate each nonvertical triangle at its own batch of planar points."""
    a = xyz[:, 0]
    n = np.cross(xyz[:, 1] - a, xyz[:, 2] - a)
    dz = -np.einsum("ijk,ik->ij", xy - a[:, None, :2], n[:, :2]) / n[:, 2, None]
    return a[:, 2, None] + dz


def _triangulate(cells):
    # Read the nested coordinates directly. Exploding the collections would
    # construct a separate GEOS polygon for every triangle before orienting it.
    groups = shapely.constrained_delaunay_triangles(cells)
    owner = np.repeat(np.arange(len(cells)), shapely.get_num_geometries(groups))
    xy = shapely.get_coordinates(shapely.orient_polygons(groups)).reshape(-1, 4, 2)
    return xy[:, :3], owner


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _simple_quads(q):
    """Choose the Delaunay diagonal only for unambiguous convex clockwise rings."""
    edges = np.roll(q, -1, axis=1) - q
    scale = (edges**2).sum(axis=2).max(axis=1)
    turns = _cross(edges, np.roll(edges, -1, axis=1))
    convex = turns.max(axis=1) < -1e-10 * scale
    # Incircle determinant relative to the last vertex. Leave nearly cyclic
    # rings to GEOS so ties keep the reference diagonal and triangle order.
    a, b, c = (q[:, i] - q[:, 3] for i in range(3))
    circle = (
        (a**2).sum(axis=1) * _cross(b, c)
        + (b**2).sum(axis=1) * _cross(c, a)
        + (c**2).sum(axis=1) * _cross(a, b)
    )
    return convex & (abs(circle) > 1e-10 * scale**2), circle > 0


def _cell_triangles(cells):
    """Batch simple polygonized faces and scatter all results in parent order."""
    if len(cells) < 128:
        return _triangulate(cells)
    cells = np.asarray(cells)
    size = shapely.get_num_coordinates(cells)
    polygon = shapely.get_type_id(cells) == shapely.GeometryType.POLYGON
    triangles = np.flatnonzero(polygon & (size == 4))
    quads = np.flatnonzero(polygon & (size == 5))
    if len(triangles) + len(quads) < len(cells) // 2:
        return _triangulate(cells)

    t = shapely.get_coordinates(cells[triangles]).reshape(-1, 4, 2)[:, :3]
    clockwise = _cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]) < 0
    triangles = triangles[clockwise]
    q = shapely.get_coordinates(cells[quads]).reshape(-1, 5, 2)[:, :4]
    simple, first = _simple_quads(q)

    counts = np.zeros(len(cells), dtype=np.intp)
    counts[triangles] = 1
    counts[quads[simple]] = 2
    fallback = counts == 0
    other, parents = _triangulate(cells[fallback])
    counts[fallback] = np.bincount(parents, minlength=fallback.sum())
    owner = np.repeat(np.arange(len(cells)), counts)
    start = counts.cumsum() - counts
    xy = np.empty((len(owner), 3, 2))
    xy[start[triangles]] = t[clockwise][:, [0, 2, 1]]
    # Match the reference ear order, including the rotation after a flip.
    for mask, corners in ((first, [0, 2, 1, 2, 0, 3]), (~first, [3, 2, 1, 1, 0, 3])):
        selected = simple & mask
        slots = start[quads[selected]]
        xy[slots[:, None] + [0, 1]] = q[selected][:, corners].reshape(-1, 2, 3, 2)
    xy[fallback[owner]] = other
    return xy, owner


def project_triangles(cells, ground, *, corner_tolerance=0.0):
    """Lift each clipped cell to its own source triangle in a local XY frame.

    Constrained triangulation visits polygon members of mixed collections,
    ignoring point and line contacts. Each output corner inherits height
    and any additional affine fields from the same parent. Faces wind
    counterclockwise in XY, independently of the source winding.
    """
    xy, owner = _cell_triangles(cells)
    xyz = ground[owner]
    heights = [height_on_triangles(xy, xyz[..., :3])]
    heights.extend(
        height_on_triangles(xy, xyz[..., [0, 1, field]])
        for field in range(3, xyz.shape[2])
    )
    vertices = np.dstack((xy, *heights))
    if corner_tolerance:
        # GEOS rounds cut cells. Keep parent corners identical to the uncut
        # triangles that still use the original coordinates and heights.
        x, y = xy[..., 0], xy[..., 1]
        matches = [
            (abs(x - xyz[:, i, None, 0]) <= corner_tolerance)
            & (abs(y - xyz[:, i, None, 1]) <= corner_tolerance)
            for i in range(3)
        ]
        unique = sum(matches) == 1
        for i, match in enumerate(matches):
            np.copyto(vertices, xyz[:, i, None], where=(unique & match)[..., None])
    vertices = vertices.reshape(-1, xyz.shape[2])
    return vertices, np.arange(len(vertices)).reshape(-1, 3)
