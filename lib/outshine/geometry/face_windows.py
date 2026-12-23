"""Find mesh faces meeting a window, in their original mesh order."""

from weakref import ref

import numpy as np
import shapely

from .mesh_crop import INVALID_XY, crop_triangles, window_codes

FACES_PER_BLOCK = 256


def scan_window_faces(vertices, faces, bounds):
    lower, upper = np.asarray(bounds).reshape(2, 2)
    faces = np.asarray(faces)
    if not len(faces):
        return np.empty(0, dtype=np.intp)
    # For sparse subsets, gather corners only for the referenced faces.
    if faces.shape[1] == 3 and len(vertices) <= 12 * len(faces):
        a, b, c = window_codes(vertices, lower, upper)[faces.T]
        return np.flatnonzero(((a & b & c) == 0) & ((a | b | c) < INVALID_XY))
    corners = vertices[faces, :2]
    return np.flatnonzero(
        ((corners.max(axis=1) >= lower) & (corners.min(axis=1) <= upper)).all(axis=1)
    )


def face_window_filter(a, b):
    """Return a conservative triangle mask for the union of closed XY boxes."""
    # Mark every cell touched by a box with a 2D difference array.
    # The subsequent prefix sums let long triangles query a whole box at once.
    origin = np.minimum(a.min(axis=0), b.min(axis=0))
    extent = np.maximum(a.max(axis=0), b.max(axis=0)) - origin
    side = int(np.clip(4 * np.sqrt(len(a)), 32, 512))
    scale = side / np.maximum(extent, 1e-6)

    def cell(points):
        return np.clip((points - origin) * scale + 1, 0, side + 2).astype(np.intp)

    p, q = cell(a), cell(b)
    left, bottom = np.minimum(p, q).T
    right, top = np.maximum(p, q).T + 1
    delta = np.zeros((side + 4, side + 4), dtype=np.int32)
    for x, y, sign in ((left, bottom, 1), (left, top, -1), (right, bottom, -1), (right, top, 1)):
        np.add.at(delta, (x, y), sign)
    occupied = delta.cumsum(axis=0).cumsum(axis=1) > 0
    sums = np.pad(occupied, ((1, 0), (1, 0))).cumsum(axis=0).cumsum(axis=1)

    def touches(vertices, faces):
        # Zero is an empty sentinel below the first occupied row or column.
        x, y = cell(vertices[:, :2]).T
        i, j, k = faces.T
        west = np.minimum(np.minimum(x[i], x[j]), x[k])
        east = np.maximum(np.maximum(x[i], x[j]), x[k]) + 1
        south = np.minimum(np.minimum(y[i], y[j]), y[k])
        north = np.maximum(np.maximum(y[i], y[j]), y[k]) + 1
        count = sums[east, north] - sums[west, north] - sums[east, south] + sums[west, south]
        return count > 0

    return touches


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
        # Reduce over contiguous face streams instead of short XY rows.
        self.low = np.empty((len(faces), 2), dtype=vertices.dtype)
        self.high = np.empty_like(self.low)
        indices = np.ascontiguousarray(faces.T)
        for axis in range(2):
            values = vertices[:, axis][indices]
            self.low[:, axis] = values.min(axis=0)
            self.high[:, axis] = values.max(axis=0)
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
