"""Compact ornamental grasses rooted in a metre of cultivated soil."""

from functools import lru_cache

import numpy as np

from .graminoid import graminoid_tuft_mesh


def trough_grasses(seed):
    return "grass blades", *_row(seed % 16)


@lru_cache(maxsize=16)
def _row(pattern):
    points, faces = [], []
    for i, x in enumerate(np.linspace(-0.4, 0.4, 5)):
        tuft = graminoid_tuft_mesh(
            pattern * 5 + i,
            blades=16,
            segments=3,
            length_m=(0.22, 0.38 + 0.04 * (pattern % 4)),
            width_m=(0.015, 0.032),
            lean_rad=(0.03, 0.28),
            bend_rad=(0.45, 1.1),
        )
        vertices = tuft["vertices"]
        points.append(vertices + [x, 0, 0])
        faces.append(tuft["faces"] + i * len(vertices))
    return np.vstack(points), np.vstack(faces)
