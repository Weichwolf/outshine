"""Planting on solid parapets and inside open balcony guards."""

from functools import lru_cache
from zlib import crc32

import numpy as np

WIDTH = 1.04
DEPTH = 0.24
HEIGHT = 0.22
RIM = 0.02


@lru_cache(maxsize=1)
def trough():
    from .facade import members

    half = WIDTH / 2
    end = DEPTH / 2
    parts = [
        members([[-half, half]], [[-HEIGHT, -0.20]], -end, end),
        members([[-half, -half + RIM], [half - RIM, half]], [[-0.20, 0]], -end, end),
    ]
    for z in (-end, end - RIM):
        parts.append(members([[-half + RIM, half - RIM]], [[-0.20, 0]], z, z + RIM))
    points, faces = zip(*parts, strict=True)
    offsets = np.cumsum([0, *map(len, points[:-1])])
    indices = np.vstack([f + i for f, i in zip(faces, offsets, strict=True)])
    soil = members([[-half + RIM, half - RIM]], [[-0.20, -0.02]], -end + RIM, end - RIM)
    return ("painted iron", np.vstack(points), indices), ("potting soil", *soil)


def planter_parts(plan, site, column, row, normal, rail):
    """Return local façade geometry, leaving the sliding door and screen clear."""
    inset = plan.depth_m - DEPTH
    if rail:
        inset -= (plan.guard_m + rail) / 2
    if site.planting is None or inset < 0.8:
        return
    identity = crc32(f"{site.seed}/{column}/{row}/{np.arctan2(*normal):.3f}".encode())
    if not rail:
        yield from parapet_garden(plan, site.planting, identity, inset)
        return
    if identity % 5 >= 3:
        return
    side = 1 if identity & 8 else -1
    x = side * (plan.width_m / 2 - WIDTH / 2 - 0.33)
    origin = np.array([x, plan.guard_height_m, inset + DEPTH / 2])
    yield from planted_trough(site.planting, identity >> 8, origin)


def parapet_garden(plan, planting, identity, inset):
    """Seat flush-front boxes on the wall with a pair of inboard shelf angles."""
    from .facade import members

    gap = 0.06
    pair = plan.width_m >= 2 * WIDTH + gap + 0.60
    count = 2 if pair and identity & 1 else 1
    for i in range(count):
        x = (i - (count - 1) / 2) * (WIDTH + gap)
        top = plan.guard_height_m
        inner = plan.depth_m - plan.guard_m
        supports = np.array([x - 0.36, x + 0.36])[:, None] + [-0.025, 0.025]
        for low, high, back in (
            (top - 0.02, top, inset),
            (top - 0.16, top - 0.02, inner - 0.02),
        ):
            yield "painted iron", *members(supports, [[low, high]], back, inner)
        origin = np.array([x, top + HEIGHT, inset + DEPTH / 2])
        yield from planted_trough(planting, (identity >> 8) + i, origin)


def planted_trough(planting, seed, origin):
    for material, points, faces in trough():
        yield material, points + origin, faces
    origin = origin - [0, RIM, 0]
    for material, leaves, triangles in planting(seed):
        yield material, leaves[:, [0, 2, 1]] + origin, triangles[:, ::-1]
