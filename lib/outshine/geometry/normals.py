"""Area-weighted shading normals for indexed triangles."""

import numpy as np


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
        if used is None:
            np.add.at(normals, corner, area)
        else:
            nearby = used[corner]
            np.add.at(normals, index[corner[nearby]], area[nearby])
    return normals / np.maximum(
        area_floor, np.linalg.norm(normals, axis=1, keepdims=True)
    )
