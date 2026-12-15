"""Find intact rectangular rooms in the final, clearance-cut interior meshes."""

from collections import defaultdict

import numpy as np


def _rectangles(vertices, faces):
    """Match two right triangles by their shared diagonal, independent of draw order."""
    opposite = {}
    for face in faces:
        if len(face) != 3:
            continue
        points = vertices[face]
        sides = points - points[[1, 2, 0]]
        diagonal = np.argmax(np.einsum("ij,ij->i", sides, sides))
        key = tuple(sorted((face[diagonal], face[(diagonal + 1) % 3])))
        tip = points[(diagonal + 2) % 3]
        if key not in opposite:
            opposite[key] = tip
            continue
        a, c = vertices[list(key)]
        b, d = opposite.pop(key), tip
        u, v = b - a, d - a
        if u[2] or v[2] or abs(u @ v) > 1e-5 or np.linalg.norm(c - a - u - v) > 1e-5:
            continue
        if min(u @ u, v @ v) > 0:
            yield np.array([a, b, c, d] if u @ u >= v @ v else [a, d, c, b])


def room_floors(local, eye, projection, shadow):
    if (
        local is None
        or "interior floor" not in local
        or "interior plaster" not in local
    ):
        return
    plaster, _ = local["interior plaster"]
    heights = defaultdict(set)
    for x, y, z in plaster:
        heights[x, y].add(z)
    vertices, faces = local["interior floor"]
    for corners in _rectangles(np.asarray(vertices), np.asarray(faces, dtype=int)):
        a, b, _, d = corners
        levels = set.intersection(*(heights[tuple(p[:2])] for p in corners))
        top = min((z for z in levels if z > a[2]), default=None)
        if top is None or a[2] not in levels:
            continue
        sun = corners @ shadow[:3, :3].T + shadow[:3, 3]
        if np.any((sun.min(0) > 1) | (sun.max(0) < -1)):
            continue
        height = top - a[2]
        box = np.vstack((corners, corners + [0, 0, height]))
        clip = box @ projection[:, :3].T + projection[:, 3]
        if clip[:, 3].max() <= 0:
            continue
        xy = clip[:, :2] / np.maximum(clip[:, 3:], 1e-6)
        lo = np.maximum(xy.min(0), -1)
        hi = np.minimum(xy.max(0), 1)
        if np.all(hi > lo):
            yield a - eye, b - a, d - a, height, lo, hi
