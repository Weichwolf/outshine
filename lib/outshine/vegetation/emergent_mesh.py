"""Attach a template to the fitted bank or split it at the water surface."""

import numpy as np

from outshine.geometry.mesh_crop import clip_at_height


def attach_shoot(above, below, mesh, root, bed, depth, direction):
    frame = np.array([(*direction, 0), (-direction[1], direction[0], 0), (0, 0, 1)])
    for name, (points, faces) in mesh.items():
        vertices = points @ frame + [*root, bed]
        if depth == 0:
            above.add(name, vertices, faces)
            continue
        level = bed + depth
        for buffers, aerial in ((above, True), (below, False)):
            points, triangles = clip_at_height(vertices, faces, level, above=aerial)
            if len(triangles):
                buffers.add(name, points, triangles)
