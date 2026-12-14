"""Linen panels and roller shades fitted behind window recesses."""

from zlib import crc32

import numpy as np

from ..facade import face_grid, members, placed, rectangles

TRACK_OFFSET_M = 0.10
HEM_RIPPLE_M = 0.035


def draw_curtains(
    meshes, opening, a, axis, normal, bottom, floor, ceiling, near, storey
):
    left, sill, right, head = opening
    width = right - left
    balcony = sill == floor
    if sill < floor:
        return
    # Local bay measures and orientation survive a change of camera origin.
    key = (left, right, *normal, storey)
    seed = crc32(np.rint(np.asarray(key) * 100).astype("<i4").tobytes())
    if seed % 5 == 0:
        return
    depth = near - TRACK_OFFSET_M
    if not balcony and width > head - sill:
        drop = 0.12 + 0.56 * ((seed >> 8) & 255) / 255
        hem = head - drop * (head - sill)
        span = [[left, right]]
        roller = members(span, [[ceiling - 0.06, ceiling]], depth - 0.03, depth + 0.03)
        bar = members(span, [[hem - 0.02, hem]], depth - 0.01, depth + 0.01)
        for fitting in (roller, bar):
            placed(meshes, "frame", *fitting, a, axis, normal, bottom)
        cloth = rectangles(span, [[hem, ceiling - 0.06]])[0]
        panel = np.column_stack((cloth, np.full(4, depth)))
        placed(meshes, "linen curtain", panel, face_grid(1), a, axis, normal, bottom)
        return

    track = members(
        [[left, right]], [[ceiling - 0.025, ceiling]], depth - 0.02, depth + 0.02
    )
    placed(meshes, "frame", *track, a, axis, normal, bottom)

    draw = 0.16 + 0.28 * ((seed >> 8) & 255) / 255
    balance = 0.05 * (((seed >> 16) & 255) / 127.5 - 1)
    if balcony:
        # Gather behind one leaf and leave the entire other leaf accessible.
        panels = ((left, draw),) if seed & 1 else ((right, -draw),)
    else:
        panels = ((left, draw + balance), (right, balance - draw))
    folds = max(2, round(width / 0.38))
    t = np.linspace(0, 1, folds * 6 + 1)
    ripple = np.sin(2 * np.pi * folds * t)
    index = 2 * np.arange(len(t) - 1)[:, None]
    faces = (index + [0, 2, 3, 0, 3, 1]).reshape(-1, 3)
    for edge, span in panels:
        x = edge + width * span * t
        hem = np.column_stack(
            (x, np.full_like(x, floor + 0.04), depth + HEM_RIPPLE_M * ripple)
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
