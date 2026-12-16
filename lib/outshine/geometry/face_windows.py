"""Find mesh faces meeting a window, in their original mesh order."""

from weakref import ref

import numpy as np
import shapely

from .mesh_crop import crop_triangles

FACES_PER_BLOCK = 256


def scan_window_faces(vertices, faces, bounds):
    lower, upper = np.asarray(bounds).reshape(2, 2)
    corners = vertices[faces, :2]
    return np.flatnonzero(
        ((corners.max(axis=1) >= lower) & (corners.min(axis=1) <= upper)).all(axis=1)
    )


def box_faces(vertices, faces, low, high):
    """Keep triangles whose bounding boxes meet the closed XYZ window."""
    # Each bit marks a separating plane. Test shared vertices once.
    outside = np.zeros(len(vertices), dtype=np.uint8)
    for i in range(3):
        x = vertices[:, i]
        outside |= (x < low[i]).astype(np.uint8) << (2 * i)
        outside |= (x > high[i]).astype(np.uint8) << (2 * i + 1)
    if np.bitwise_and.reduce(outside):
        return faces[:0]
    i, j, k = faces.T
    return faces[(outside[i] & outside[j] & outside[k]) == 0]


class FaceWindows:
    def __init__(self, vertices, faces):
        corners = vertices[faces, :2]
        self.low = corners.min(axis=1)
        self.high = corners.max(axis=1)
        middle = (self.low + self.high) * 0.5
        bands = max(1, int(np.sqrt(len(faces) / FACES_PER_BLOCK)))
        east = middle[:, 0] - middle[:, 0].min(initial=np.inf)
        column = np.floor(east * (bands / (east.max(initial=0.0) or 1.0)))
        self.order = np.lexsort((middle[:, 1], column))
        starts = np.arange(0, len(faces), FACES_PER_BLOCK)
        low = np.minimum.reduceat(self.low[self.order], starts, axis=0)
        high = np.maximum.reduceat(self.high[self.order], starts, axis=0)
        self.blocks = shapely.STRtree(
            shapely.box(low[:, 0], low[:, 1], high[:, 0], high[:, 1])
        )

    def indices(self, bounds):
        lower, upper = np.asarray(bounds).reshape(2, 2)
        blocks = self.blocks.query(shapely.box(*bounds))
        slots = (blocks[:, None] * FACES_PER_BLOCK + np.arange(FACES_PER_BLOCK)).ravel()
        candidates = self.order[slots[slots < len(self.order)]]
        matches = (
            (self.high[candidates] >= lower) & (self.low[candidates] <= upper)
        ).all(axis=1)
        return np.sort(candidates[matches])


class MeshFaceWindows:
    def __init__(self):
        self._indices = {}

    def indices(self, name, vertices, faces, bounds):
        if len(faces) <= FACES_PER_BLOCK:
            return scan_window_faces(vertices, faces, bounds)
        entry = self._indices.get(name)
        if entry is None or entry[0]() is not vertices or entry[1]() is not faces:
            entry = ref(vertices), ref(faces), FaceWindows(vertices, faces)
            self._indices[name] = entry
        return entry[2].indices(bounds)

    def crop(self, name, vertices, faces, bounds):
        selected = faces[self.indices(name, vertices, faces, bounds)]
        used, indexed = np.unique(selected, return_inverse=True)
        return crop_triangles(vertices[used], indexed.reshape(-1, 3), bounds)
