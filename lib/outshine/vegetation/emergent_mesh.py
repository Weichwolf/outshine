"""Attach a template to the fitted bank or split it at the water surface."""

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.mesh_crop import clip_at_height


class EmergentMeshes(MeshBuffers):
    """Expanded wet crossings and reusable templates for exposed plants."""

    def __init__(self):
        super().__init__()
        self.templates = {}

    def place(self, mesh, root, bed, direction):
        _, positions = self.templates.setdefault(id(mesh), (mesh, []))
        positions.append((*root, bed, np.arctan2(direction[1], direction[0]), 1.0))

    def batches(self):
        for mesh, positions in self.templates.values():
            yield next(iter(mesh)), mesh, np.asarray(positions, dtype="f4")


def attach_shoot(above, below, mesh, root, bed, depth, direction):
    if depth == 0 and isinstance(above, EmergentMeshes):
        above.place(mesh, root, bed, direction)
        return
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
