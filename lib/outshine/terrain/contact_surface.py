"""Join fitted contact patches to the base terrain surface."""

import numpy as np

from .ground_surface import partition_ground, terrain_triangles


def compound_ground(vertices, quads, junctions, footprint):
    if not junctions:
        return vertices, terrain_triangles(quads)
    points, faces = [], []
    offset = 0
    parts = partition_ground(
        vertices,
        quads,
        np.zeros(len(quads), dtype=int),
        {0: "land", 1: "junction"},
        {1: footprint},
    )
    for name, xyz, indices in parts:
        if name == "land":
            used, inverse = np.unique(indices, return_inverse=True)
            points.append(xyz[used])
            faces.append(offset + inverse.reshape(-1, 3))
            offset += len(used)
    for junction in junctions:
        points.append(junction.mesh.vertices)
        faces.append(offset + junction.mesh.triangles)
        offset += len(junction.mesh.vertices)
    return np.concatenate(points), np.concatenate(faces)
