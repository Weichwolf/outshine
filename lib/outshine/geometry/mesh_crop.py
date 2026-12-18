"""Clip triangular surfaces to geographic windows and levels without adding caps."""

from itertools import pairwise

import numpy as np

INVALID_XY = 1 << 4


def _clip_edge(polygon, axis, edge, sign):
    output = []
    previous = polygon[-1]
    before = sign * (previous[axis] - edge)
    for point in polygon:
        after = sign * (point[axis] - edge)
        if before * after < 0:
            start, stop = (
                (previous, point) if previous[axis] < point[axis] else (point, previous)
            )
            crossing = start + (edge - start[axis]) / (stop[axis] - start[axis]) * (
                stop - start
            )
            crossing[axis] = edge
            output.append(crossing)
        if after >= 0:
            output.append(point)
        previous, before = point, after
    return output


def window_codes(vertices, lower, upper):
    """Encode the four separating half-planes and invalid XY coordinates."""
    x, y = vertices[:, :2].T
    codes = (~(x >= lower[0])).astype(np.uint8)
    codes |= (~(x <= upper[0])).astype(np.uint8) << 1
    codes |= (~(y >= lower[1])).astype(np.uint8) << 2
    codes |= (~(y <= upper[1])).astype(np.uint8) << 3
    codes |= (np.isnan(x) | np.isnan(y)).astype(np.uint8) * INVALID_XY
    return codes


def crop_triangles(vertices, faces, bounds):
    if not len(faces):
        return vertices[:0], faces
    lower, upper = np.asarray(bounds).reshape(2, 2)
    a, b, c = window_codes(vertices, lower, upper)[faces.T]
    combined = a | b | c
    inside = combined == 0
    touches = (combined < INVALID_XY) & ~inside & ((a & b & c) == 0)
    clipped = []
    for polygon in vertices[faces[touches]]:
        for axis, edge, sign in (
            (0, lower[0], 1),
            (1, lower[1], 1),
            (0, upper[0], -1),
            (1, upper[1], -1),
        ):
            polygon = _clip_edge(polygon, axis, edge, sign)
            if len(polygon) < 3:
                break
        clipped.extend((polygon[0], a, b) for a, b in pairwise(polygon[1:]))
    used, kept = np.unique(faces[inside], return_inverse=True)
    if not clipped:
        return vertices[used], kept.reshape(-1, 3)
    extra = np.asarray(clipped).reshape(-1, 3)
    new_faces = np.arange(len(used), len(used) + len(extra)).reshape(-1, 3)
    return np.vstack((vertices[used], extra)), np.vstack(
        (kept.reshape(-1, 3), new_faces)
    )


def clip_at_height(vertices, faces, height, *, above):
    """Retain one side of a level surface and insert shared contact vertices."""
    sign = 1 if above else -1
    distances = sign * (vertices[faces, 2] - height)
    inside = (distances >= 0).all(axis=1)
    if inside.all():
        return vertices, faces
    crossing = ~inside & (distances > 0).any(axis=1)
    used, indices = np.unique(faces[inside], return_inverse=True)
    keep = indices.reshape(-1, 3)
    clipped = []
    for triangle in vertices[faces[crossing]]:
        polygon = _clip_edge(triangle, 2, height, sign)
        clipped.extend((polygon[0], a, b) for a, b in pairwise(polygon[1:]))
    if not clipped:
        return vertices[used], keep
    extra = np.asarray(clipped).reshape(-1, 3)
    new_faces = len(used) + np.arange(len(extra)).reshape(-1, 3)
    return np.vstack((vertices[used], extra)), np.vstack((keep, new_faces))
