"""Shared obcordate leaflet geometry for wood sorrels."""

from functools import cache

import numpy as np

HALF_LEAFLET = np.array(
    [
        [0, 0],
        [0.23, 0.12],
        [0.46, 0.32],
        [0.56, 0.57],
        [0.57, 0.78],
        [0.48, 0.94],
        [0.31, 1],
        [0.16, 0.95],
        [0, 0.76],
    ]
)


@cache
def leaflet(detailed):
    half = HALF_LEAFLET if detailed else HALF_LEAFLET[[0, 2, 4, 6, 8]]
    profile = np.concatenate((half, half[-2:0:-1] * [-1, 1]))
    x, y = profile.T
    curve = 0.065 * (1 - np.abs(x) / 0.57) - 0.095 * y**2
    curve[0] = 0
    points = np.vstack(([0, 0.46, 0.063], np.column_stack((profile, curve))))
    border = np.arange(1, len(points))
    faces = np.column_stack(
        (np.zeros(len(border), dtype=int), border, np.roll(border, -1))
    )
    return points, faces
