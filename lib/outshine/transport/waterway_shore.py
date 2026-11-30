"""Extract the water edge from the same triangles that form the open banks."""

from itertools import pairwise

import numpy as np

from outshine.transport.road_tunnels import wall_panels


def bank_sections(profile, ground, rim):
    for (a, b), (left, right) in zip(pairwise(profile), pairwise(rim), strict=True):
        t = np.r_[0.0, ground.end_breaks(left, right), 1.0]
        lower = a + t[:, None] * (b - a)
        upper_xy = left + t[:, None] * (right - left)
        lower[[0, -1]] = (a, b)
        upper_xy[[0, -1]] = (left, right)
        yield lower, np.c_[upper_xy, ground.heights(upper_xy)]


def _segments(points):
    return np.stack((points[:-1], points[1:]), axis=1)


def draw_bank(meshes, sections, *, reverse):
    low = np.concatenate([_segments(lower) for lower, _ in sections])
    high = np.concatenate([_segments(upper) for _, upper in sections])
    bank = (np.linalg.norm(high[:, :, :2] - low[:, :, :2], axis=2) > 1e-6).any(axis=1)
    wall_panels(meshes, low[~bank], high[~bank], reverse=reverse)
    if bank.any():
        points = np.concatenate((low[bank], high[bank, ::-1]), axis=1).reshape(-1, 3)
        quads = np.arange(len(points)).reshape(-1, 4)
        faces = quads[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
        meshes.add("ground", points, faces[:, ::-1] if reverse else faces)


def _wet_bank(lower, upper, depth, *, reverse):
    height = upper[:, 2] - lower[:, 2]
    fraction = np.divide(depth, height, out=np.ones_like(height), where=height > depth)
    shore = lower + fraction[:, None] * (upper - lower)
    diagonal = lower[:-1] + fraction[1:, None] * (upper[1:] - lower[:-1])
    water = lower + [0, 0, depth]
    points = np.stack((water[:-1], water[1:], shore[1:], diagonal, shore[:-1]), axis=1)
    faces = points[:, [[0, 1, 2], [0, 2, 3], [0, 3, 4]]].reshape(-1, 3, 3)
    area = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])[:, 2]
    visible = faces[abs(area) > 1e-10]
    return visible[:, ::-1] if reverse else visible


def draw_open_water(meshes, edges, depth):
    faces = []
    for (left, left_rim), (right, right_rim) in zip(*edges, strict=True):
        a = left + [0, 0, depth]
        b = right + [0, 0, depth]
        # Keep the floor's diagonal and insert every side vertex from the banks.
        faces.extend(
            (
                np.stack((a[:-1], a[1:], np.broadcast_to(b[-1], a[:-1].shape)), axis=1),
                np.stack((b[1:], b[:-1], np.broadcast_to(a[0], b[:-1].shape)), axis=1),
                _wet_bank(left, left_rim, depth, reverse=True),
                _wet_bank(right, right_rim, depth, reverse=False),
            )
        )
    points = np.concatenate(faces).reshape(-1, 3)
    meshes.add("water", points, np.arange(len(points)).reshape(-1, 3))
