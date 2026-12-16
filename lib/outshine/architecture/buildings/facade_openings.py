"""Shared window reveals, sills, door leaves and glazed entries."""

from itertools import pairwise

import numpy as np
import shapely

from outshine.materials.glazing import WINDOW_GLAZING

from .facade_geometry import (
    clipped_wall,
    face_grid,
    members,
    pane_dividers,
    placed,
    rectangles,
)
from .facade_layout import RELIEF_M, SILL_MARGIN_M, WINDOW_RECESS_M


def draw_window_sill(meshes, opening, clear, a, axis, normal, bottom):
    x0, z0, x1, _ = opening
    ledge = (x0 - SILL_MARGIN_M, z0 - SILL_MARGIN_M, x1 + SILL_MARGIN_M, z0)
    if clear.covers(shapely.box(*ledge)):
        sill = members([[ledge[0], ledge[2]]], [[ledge[1], z0]], 0, RELIEF_M)
        placed(meshes, "window sill", *sill, a, axis, normal, bottom)


def opening_parts(
    opening,
    material,
    detail,
    *,
    continuous_floor=False,
    glazed_entry=False,
    transom=None,
    recess=WINDOW_RECESS_M,
):
    x0, z0, x1, z1 = opening
    depth = recess if detail else 0.0
    profile = rectangles([[x0, x1]], [[z0, z1]])[0]
    panel = np.column_stack((profile, np.full(4, -depth)))
    if glazed_entry:
        glass = (x0 + 0.105, z0 + 0.24, x1 - 0.24, z1 - 0.095)
        leaf, faces = clipped_wall(shapely.box(*opening), [shapely.box(*glass)])
        leaf[:, 2] = -depth
        yield material, leaf, faces
        x0_glass, z0_glass, x1_glass, z1_glass = glass
        pane = rectangles([[x0_glass, x1_glass]], [[z0_glass, z1_glass]])[0]
        yield WINDOW_GLAZING, np.column_stack((pane, np.full(4, -depth))), face_grid(1)
    else:
        yield material, panel, face_grid(1)
    if detail:
        reveal = np.vstack((panel, np.column_stack((profile, np.zeros(4)))))
        sides = np.array([[0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]])
        if continuous_floor:
            sides = sides[1:]
        yield "window sill", reveal, sides[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
        vertical = [[x0, x0 + 0.055]]
        if material in ("glass", WINDOW_GLAZING) and x1 - x0 >= 1.25:
            centres = x0 + pane_dividers(x1 - x0)
            vertical.extend(centres[:, None] + [-0.023, 0.023])
        vertical.append([x1 - 0.055, x1])
        frame = "ivory enamel" if glazed_entry else "frame"
        yield frame, *members(vertical, [[z0, z1 - 0.055]], -depth, -0.045)
        yield frame, *members([[x0, x1]], [[z1 - 0.055, z1]], -depth, -0.045)
        if transom is not None and z1 - transom >= 0.30:
            spans = [[left[1], right[0]] for left, right in pairwise(vertical)]
            yield (
                "frame",
                *members(spans, [[transom - 0.035, transom + 0.035]], -depth, -0.045),
            )
        if material == "entrance door":
            yield from _entry_leaf(opening, depth, glass if glazed_entry else None)


def _entry_leaf(opening, depth, glass):
    """Mount the infill and hardware on the recessed door backing."""
    x0, z0, x1, z1 = opening
    left, right = x0 + 0.075, x1 - 0.075
    yield (
        "stainless steel",
        *members([[left, right]], [[z0 + 0.035, z0 + 0.205]], -depth, -depth + 0.006),
    )
    latch = x1 - 0.19
    if glass is not None:
        yield from _public_pull(latch, z0, depth, glass)
        return
    height = z0 + 1.03
    edges = np.linspace(left, latch - 0.06, 9)
    slats = np.column_stack((edges[:-1], edges[1:] - 0.008))
    yield (
        "timber louvre",
        *members(slats, [[z0 + 0.23, z1 - 0.08]], -depth, -depth + 0.022),
    )
    yield (
        "stainless steel",
        *members(
            [[latch - 0.025, latch + 0.025]],
            [[height - 0.12, height + 0.04]],
            -depth,
            -depth + 0.008,
        ),
    )
    yield (
        "stainless steel",
        *members(
            [[latch - 0.012, latch + 0.012]],
            [[height - 0.014, height + 0.014]],
            -depth + 0.008,
            -depth + 0.082,
        ),
    )
    yield (
        "stainless steel",
        *members(
            [[latch - 0.13, latch + 0.012]],
            [[height - 0.012, height + 0.012]],
            -depth + 0.082,
            -depth + 0.104,
        ),
    )


def _public_pull(latch, sill, depth, glass):
    """Anchor the pull to the lock stile and mark the clear pane at two heights."""
    mounts = sill + np.array([[0.78, 0.82], [1.48, 1.52]])
    yield (
        "stainless steel",
        *members([[latch - 0.018, latch + 0.018]], mounts, -depth, -depth + 0.075),
    )
    yield (
        "ivory enamel",
        *members(
            [[latch - 0.02, latch + 0.02]],
            [[sill + 0.70, sill + 1.60]],
            -depth + 0.075,
            -depth + 0.115,
        ),
    )
    left, _, right, _ = glass
    edges = np.linspace(left + 0.035, right - 0.035, 9)
    spans = np.column_stack((edges[:-1] + 0.008, edges[1:] - 0.008))
    bands = sill + np.array([[0.90, 0.96], [1.39, 1.45]])
    for i, finish in enumerate(("ivory enamel", "green enamel")):
        marks = rectangles(spans[i::2], bands)
        points = marks.reshape(-1, 2)
        yield (
            finish,
            np.column_stack((points, np.full(len(points), -depth + 0.002))),
            face_grid(len(marks)),
        )
