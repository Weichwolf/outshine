"""Close a validated conforming transport surface with vertical sides and a bottom."""

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M


def _sorted_boundary(triangles):
    edges = triangles[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)
    keys = np.sort(edges, axis=1)
    _, first, inverse, counts = np.unique(
        keys, axis=0, return_index=True, return_inverse=True, return_counts=True
    )
    if np.any(counts > 2):
        raise ValueError("nonmanifold surface edge")
    directed = np.where(edges[:, 0] < edges[:, 1], 1, -1)
    sums = np.bincount(inverse, weights=directed, minlength=len(counts))
    if np.any(sums[counts == 2] != 0):
        raise ValueError("shared surface edge has inconsistent orientation")
    return edges[first[counts == 1]]


def _projected_area(vertices, triangles):
    points = vertices[triangles, :2]
    a, b = points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]
    return a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]


def _orient_surface(vertices, triangles):
    triangles = np.array(triangles, dtype=np.uint32, copy=True)
    cross = _projected_area(vertices, triangles)
    if np.any(cross == 0):
        raise ValueError("surface has zero projected area")
    reverse = cross < 0
    triangles[reverse] = triangles[reverse, ::-1]
    return triangles


def _join_layers(top, bottom, triangles):
    edges = _sorted_boundary(triangles)
    starts, a = np.unique(edges[:, 0], return_counts=True)
    ends, b = np.unique(edges[:, 1], return_counts=True)
    if not (np.array_equal(starts, ends) and np.all(a == 1) and np.all(b == 1)):
        raise ValueError("boundary must be disjoint closed loops")
    count = len(top)
    if count > np.iinfo(np.uint32).max // 2:
        raise ValueError("closed body exceeds uint32 vertex capacity")
    if not np.all(bottom[:, 2] < top[:, 2]):
        raise ValueError("vertical depth is not representable at these heights")
    a, b = edges.T
    sides = np.stack(
        (np.c_[a, a + count, b], np.c_[b, a + count, b + count]), axis=1
    ).reshape(-1, 3)
    return Mesh(
        np.vstack((top, bottom)),
        np.vstack((triangles, triangles[:, ::-1] + count, sides)),
    )


def close_surface(surface: Mesh, depth_m: float) -> Mesh:
    """Close a conforming, nonoverlapping XY surface using its explicit XYZ heights.

    The caller must already have verified the projected geometry, including holes
    and absence of T junctions. This operation checks edge incidence, boundary
    loops and nonzero projected faces; it does not solve heights or traffic rules.
    Vertices are retained once across top interfaces. Bottom heights are lowered
    vertically by depth_m; outer and hole boundaries receive outward facing walls.
    """
    if not isinstance(surface, Mesh):
        raise ValueError("one owned Mesh is required")  # noqa: TRY004
    if not np.isfinite(depth_m) or depth_m <= 0:
        raise ValueError("positive finite vertical depth required")
    if not len(surface.triangles):
        raise ValueError("surface must contain triangles")
    top = surface.vertices
    if depth_m > np.finfo(np.float64).max + min(0.0, float(top[:, 2].min())):
        raise ValueError("bottom height would overflow")
    bottom = top.copy()
    bottom[:, 2] -= depth_m
    return _join_layers(top, bottom, _orient_surface(top, surface.triangles))


def slab_for_rendering(solid: Mesh, top_count: int) -> tuple[Mesh, int]:
    """Preserve slab closure when scene coordinates collapse in float32."""
    count = len(solid.vertices) // 2
    with np.errstate(over="ignore"):
        top = solid.vertices[:count].astype(np.float32).astype(float)
    if not np.isfinite(top).all():
        return solid, top_count
    triangles = solid.triangles[:top_count]
    signed_area = _projected_area(top, triangles)
    if (signed_area > 0).all():
        return solid, top_count
    triangles = triangles[signed_area != 0]
    if not len(triangles):
        return solid, top_count

    with np.errstate(over="ignore"):
        bottom = solid.vertices[count:].astype(np.float32).astype(float)
    if not np.isfinite(bottom).all():
        return solid, top_count
    _, first, remap = np.unique(
        top[:, :2], axis=0, return_index=True, return_inverse=True
    )
    if any(
        np.max(abs(layer[:, 2] - layer[first[remap], 2])) > CONTACT_TOLERANCE_M
        for layer in (top, bottom)
    ):
        return solid, top_count
    faces = remap[triangles]
    used, indices = np.unique(faces, return_inverse=True)
    top, bottom = top[first[used]], bottom[first[used]]
    faces = _orient_surface(top, indices.reshape(faces.shape))
    if not shapely.coverage_is_valid(shapely.polygons(top[faces, :2])):
        return solid, top_count
    try:
        return _join_layers(top, bottom, faces), len(faces)
    except ValueError:
        return solid, top_count
