"""Paired linen panels on a ceiling track inside a fitted window recess."""

from zlib import crc32

import numpy as np

from ..facade import members, placed


def draw_curtains(
    meshes, opening, a, axis, normal, bottom, floor, ceiling, near, storey
):
    left, sill, right, head = opening
    width = right - left
    if sill <= floor or width > head - sill:
        return
    # Local bay measures and orientation survive a change of camera origin.
    key = (left, right, *normal, storey)
    seed = crc32(np.rint(np.asarray(key) * 100).astype("<i4").tobytes())
    if seed % 5 == 0:
        return
    depth = near - 0.10
    track = members(
        [[left, right]], [[ceiling - 0.025, ceiling]], depth - 0.02, depth + 0.02
    )
    placed(meshes, "frame", *track, a, axis, normal, bottom)

    draw = 0.16 + 0.28 * ((seed >> 8) & 255) / 255
    balance = 0.05 * (((seed >> 16) & 255) / 127.5 - 1)
    folds = max(2, round(width / 0.38))
    t = np.linspace(0, 1, folds * 6 + 1)
    ripple = np.sin(2 * np.pi * folds * t)
    index = 2 * np.arange(len(t) - 1)[:, None]
    faces = (index + [0, 2, 3, 0, 3, 1]).reshape(-1, 3)
    for edge, span in ((left, draw + balance), (right, balance - draw)):
        x = edge + width * span * t
        hem = np.column_stack(
            (x, np.full_like(x, floor + 0.04), depth + 0.035 * ripple)
        )
        top = hem.copy()
        top[:, 1] = ceiling - 0.025
        top[:, 2] = depth + 0.016 * ripple
        cloth = np.stack((hem, top), axis=1).reshape(-1, 3)
        placed(
            meshes,
            "linen curtain",
            cloth,
            faces if span > 0 else faces[:, ::-1],
            a,
            axis,
            normal,
            bottom,
        )
