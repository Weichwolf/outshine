"""Recess cladding within a solid balcony guard, below the planter bearing."""

from functools import lru_cache

import numpy as np

from .facade_geometry import face_grid, members, rectangles


def guard_cladding(plan, seed, detailed):
    enamel = bool(seed & 4)
    tint = (seed >> 5) % 3
    if enamel:
        material = "green enamel " + ("#45665e", "#4e6171", "#965e49")[tint]
    else:
        material = "timber louvre " + ("#a66d44", "#bb885e", "#8b5f44")[tint]
    rim, backing, field = _guard_front(plan, enamel, detailed)
    yield "wall", *rim
    if backing is not None:
        yield "frame", *backing
    yield material, *field


def without_front(points, faces, depth):
    return faces[~np.all(points[faces, 2] == depth, axis=1)]


@lru_cache(maxsize=128)
def _guard_front(plan, enamel, detailed):
    half = plan.width_m / 2
    height = plan.guard_height_m
    front = plan.depth_m
    edge = half - plan.guard_m
    low, high = 0.08, height - 0.09

    def flat(quads, depth):
        xy = quads.reshape(-1, 2)
        return np.column_stack((xy, np.full(len(xy), depth))), face_grid(len(quads))

    border = np.vstack(
        (
            rectangles([[-half, -edge], [edge, half]], [[0, height]]),
            rectangles([[-edge, edge]], [[0, low], [high, height]]),
        )
    )
    rim = flat(border, front)
    field = rectangles([[-edge, edge]], [[low, high]])
    if not detailed:
        return rim, None, flat(field, front)

    back = front - 0.035
    opening = field[0]
    sides = np.stack((opening, np.roll(opening, -1, axis=0)), axis=1)
    reveal = sides[:, [0, 1, 1, 0]].reshape(-1, 2)
    lining = np.column_stack((reveal, np.tile([front, front, back, back], 4)))
    panel, _ = flat(field, back)
    backing = np.vstack((lining, panel)), face_grid(5)
    divisions = np.linspace(
        -edge, edge, 1 + round(2 * edge / (0.72 if enamel else 0.145))
    )
    strips = np.column_stack((divisions[:-1] + 0.005, divisions[1:] - 0.005))
    points, faces = members(strips, [[low + 0.01, high - 0.01]], back, front - 0.009)
    return rim, backing, (points, faces[~np.all(points[faces, 2] == back, axis=1)])
