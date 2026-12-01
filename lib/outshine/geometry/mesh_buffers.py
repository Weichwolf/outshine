"""Accumulate indexed surface geometry by material."""

import numpy as np


class MeshBuffers(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.surface_blends = {}

    def add(self, name, vertices, faces):
        points, triangles = self.setdefault(name, ([], []))
        triangles.extend((np.asarray(faces) + len(points)).tolist())
        points.extend(np.asarray(vertices).tolist())
