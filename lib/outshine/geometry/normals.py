"""Area-weighted shading normals for indexed triangles."""

import numpy as np

from .mesh_buffers import ordered_rows


def vertex_normals(vertices, triangles, *, used=None, area_floor=1e-15):
    if used is not None:
        triangles = triangles[used[triangles].any(axis=1)]
        index = np.cumsum(used, dtype=np.int32) - 1
        normals = np.zeros((np.count_nonzero(used), 3), dtype=vertices.dtype)
    else:
        normals = np.zeros_like(vertices)
    a, b, c = vertices[triangles].transpose((1, 0, 2))
    area = np.cross(b - a, c - a)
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
    first, index = ordered_rows(keys)
    normals = vertex_normals(vertices[first], index[triangles])
    return np.split(normals[index].astype("f4"), offsets[1:-1])
