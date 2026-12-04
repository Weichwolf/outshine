"""Buffer stops for closed underground storage tracks."""

import numpy as np

from .rail_hardware._geometry import SLEEPER

BUFFER_WALL_SETBACK_M = 1.8


def buffer_stop(bore, gauge):
    centre = bore.points[:, [0, -1]].mean(axis=1)
    length = np.linalg.norm(np.diff(centre[:, :2], axis=0), axis=1)
    backwards = np.r_[0, np.cumsum(length[::-1])]
    if backwards[-1] <= BUFFER_WALL_SETBACK_M + 0.5:
        return ()
    index = len(centre) - np.searchsorted(backwards, BUFFER_WALL_SETBACK_M) - 1
    tangent = (centre[index + 1, :2] - centre[index, :2]) / length[index]
    across = tangent[::-1] * [-1, 1]
    base = np.array(
        [np.interp(BUFFER_WALL_SETBACK_M, backwards, row[::-1]) for row in centre.T]
    )
    parts = (
        (0, 0.95, 0.28, gauge + 0.4, 0.24),
        (-gauge / 2, 0, 0.85, 0.22, 1.02),
        (gauge / 2, 0, 0.85, 0.22, 1.02),
    )
    products = []
    for offset, rise, depth, width, height in parts:
        xyz = np.empty_like(SLEEPER.vertices)
        xyz[:, :2] = (
            base[:2]
            + SLEEPER.vertices[:, :1] * tangent * depth
            + (SLEEPER.vertices[:, 1:2] * width + offset) * across
        )
        xyz[:, 2] = base[2] + rise + SLEEPER.vertices[:, 2] * height
        products.append(("bridge metal", xyz, SLEEPER.triangles))
    return tuple(products)
