"""Loose seating at the short ends of a sliding-door balcony."""

from functools import lru_cache
from zlib import crc32

import numpy as np

from .balcony_planters import DEPTH
from .facade_geometry import members

CHAIR_DEPTH_M = 0.56


@lru_cache(maxsize=2)
def armchair(side):
    """Local X points toward the backrest. Mirror the complete frame together."""
    def part(spans, heights, lo, hi, *, lean=False):
        points, faces = members(spans, heights, lo, hi)
        if lean:
            points[:, 0] += (points[:, 1] - 0.44) * 0.18
        if side < 0:
            points[:, 0] *= -1
            faces = faces[:, ::-1]
        return points, faces

    frame = []
    for z in (0.12, 0.62):
        frame.extend(
            (
                part([[0.025, 0.055], [0.43, 0.46]], [[0, 0.41]], z, z + 0.03),
                part([[0, 0.46]], [[0.41, 0.44]], z, z + 0.03),
                part([[0.43, 0.46]], [[0.44, 0.93]], z, z + 0.03, lean=True),
                part([[0.065, 0.095]], [[0.44, 0.65]], z, z + 0.03),
                part([[0.04, 0.47]], [[0.65, 0.68]], z - 0.01, z + 0.04),
            )
        )
    frame.append(part([[0.43, 0.46]], [[0.90, 0.93]], 0.15, 0.62, lean=True))
    points, faces = zip(*frame, strict=True)
    offsets = np.cumsum([0, *map(len, points[:-1])])
    return (
        (
            "ivory enamel",
            np.vstack(points),
            np.vstack([f + i for f, i in zip(faces, offsets, strict=True)]),
        ),
        (None, *part([[0, 0.45]], [[0.414, 0.438]], 0.15, 0.62)),
        (None, *part([[0.433, 0.457]], [[0.49, 0.9]], 0.15, 0.62, lean=True)),
    )


def seating(plan, seed, column, row, normal):
    # Reserve the fin envelope, a clear central passage and space under troughs.
    inner = plan.width_m / 2 - plan.guard_m - 0.15 - CHAIR_DEPTH_M
    if inner < 0.5 or plan.depth_m - plan.guard_m - DEPTH < 0.72:
        return
    key = crc32(f"seat/{seed}/{column}/{row}/{np.arctan2(*normal):.3f}".encode())
    if key % 4 == 0:
        return
    fabric = "ochre canvas" if key & 4 else "pine canvas"
    sides = (-1, 1) if inner >= 0.60 and key & 8 else (1 if key & 16 else -1,)
    for side in sides:
        for material, points, faces in armchair(side):
            yield material or fabric, points + [side * inner, 0, 0], faces
