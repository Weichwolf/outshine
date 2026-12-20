"""Area-weighted shading normals for indexed triangles."""

import numpy as np

from .mesh_buffers import ordered_rows, unique_rows


def face_vectors(vertices, triangles):
    """Return twice the oriented triangle areas, in original face order."""
    block = 8192
    if len(triangles) <= block:
        a, b, c = vertices[triangles].transpose(1, 0, 2)
        return np.cross(b - a, c - a)

    # Gather one block of each corner at a time. Reuse the private corner
    # arrays for edge vectors and avoid copying strided vertices per block.
    vertices = np.ascontiguousarray(vertices)
    area = np.empty((len(triangles), 3), dtype=vertices.dtype)
    for start in range(0, len(triangles), block):
        rows = slice(start, start + block)
        a, b, c = np.take(vertices, triangles[rows].T, axis=0)
        b -= a
        c -= a
        area[rows] = np.cross(b, c)
    return area


def vertex_normals(vertices, triangles, *, used=None, area_floor=1e-15):
    if used is not None:
        triangles = triangles[used[triangles].any(axis=1)]
        index = np.cumsum(used, dtype=np.int32) - 1
        normals = np.zeros((np.count_nonzero(used), 3), dtype=vertices.dtype)
    else:
        normals = np.zeros_like(vertices)
    area = face_vectors(vertices, triangles)
    for corner in triangles.T:
        if used is not None:
            nearby = used[corner]
            corner = index[corner[nearby]]
            contribution = area[nearby]
        else:
            contribution = area
        # One-dimensional scatter retains the face order of each component.
        for component, values in zip(normals.T, contribution.T, strict=True):
            np.add.at(component, corner, values)
    return normals / np.maximum(
        area_floor, np.linalg.norm(normals, axis=1, keepdims=True)
    )


def _weld_groups(keys):
    """Group rounded XYZ positions, retaining the first vertex of each group."""
    if len(keys) < 8192:
        return ordered_rows(keys)
    return unique_rows(keys)


def welded_vertex_normals(meshes, *, tolerance):
    """Share area-weighted normals between separate draws of the same surface."""
    counts = np.array([len(vertices) for vertices, _ in meshes])
    offsets = np.r_[0, np.cumsum(counts)]
    vertices = np.concatenate([vertices for vertices, _ in meshes])
    triangles = np.concatenate([
        faces + start for (_, faces), start in zip(meshes, offsets[:-1], strict=True)
    ])
    # Merge only positions. The callers keep their original geometry and indices.
    keys = np.rint(vertices / tolerance).astype(np.int64)
    first, index = _weld_groups(keys)
    normals = vertex_normals(vertices[first], index[triangles])
    return np.split(normals[index].astype("f4"), offsets[1:-1])
