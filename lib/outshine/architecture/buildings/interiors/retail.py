"""Modular window displays facing outwards, with circulation behind."""

from functools import lru_cache

import numpy as np

from ..facade import members, placed

MODULE_M = 0.52
CASE_DEPTH_M = 0.42
GLASS_GAP_M = 0.10
AISLE_M = 0.95


@lru_cache(maxsize=24)
def display_module(use, variant):
    """Local X runs along the window, positive depth points towards the street."""
    parts = []

    def add(material, spans, levels, back, front):
        parts.append((material, *members(spans, levels, back, front)))

    half = MODULE_M / 2 - 0.006
    span = [[-half, half]]
    top = (0.65, 0.91, 0.77, 1.04)[variant] if use == "shop" else 0.56
    add("painted iron", [[-0.22, 0.22]], [[0, 0.08]], -0.38, -0.04)
    add("interior joinery", span, [[0.08, top - 0.035]], -0.41, -0.01)
    add(
        "ivory enamel" if use == "pharmacy" else "timber louvre",
        span,
        [[top - 0.035, top]],
        -CASE_DEPTH_M,
        0,
    )
    if use == "shop":
        fabric = ("pine canvas", "ochre canvas", "awning canvas", "book cloth")[variant]
        lip = top + (0.32 if variant % 2 else 0.40)
        add(fabric, [[-0.19, 0.19]], [[top, lip]], -0.30, -0.12)
        for depth in (-0.29, -0.15):
            add(
                "book linen",
                [[-0.11, -0.08], [0.08, 0.11]],
                [[lip, lip + 0.13]],
                depth,
                depth + 0.02,
            )
            add(
                "book linen",
                [[-0.11, 0.11]],
                [[lip + 0.13, lip + 0.16]],
                depth,
                depth + 0.02,
            )
    else:
        pharmacy = use == "pharmacy"
        posts = [[-half, -half + 0.022], [half - 0.022, half]]
        frame = "ivory enamel" if pharmacy else "timber louvre"
        levels = 4 if pharmacy else 3
        pitch = 0.29 if pharmacy else 0.36
        add(frame, posts, [[top, top + pitch * levels]], -0.40, -0.025)
        for level in range(levels):
            z = top + level * pitch
            add(
                frame,
                [[-half + 0.022, half - 0.022]],
                [[z + pitch - 0.022, z + pitch]],
                -0.40,
                -0.025,
            )
            count = 5 if pharmacy else 3
            step = 0.44 / count
            centres = (np.arange(count) - (count - 1) / 2) * step
            packs = centres[:, None] + np.array([-0.43, 0.43]) * step
            height = pitch * (0.56 + 0.08 * ((variant + level) % 3))
            add(
                "ivory enamel" if pharmacy else "kraft carton",
                packs,
                [[z, z + height]],
                -0.26,
                -0.07,
            )
            label = ("green enamel", "book cloth", "ochre canvas", "book linen")[
                (variant + level) % 4
            ]
            add(label, packs, [[z + height * 0.45, z + height * 0.72]], -0.07, -0.068)
    return tuple(parts)


def draw_display(meshes, xy, opening, use, a, axis, normal, floor, height):
    left, _, right, _ = opening
    depth = xy[0, 1] - GLASS_GAP_M
    if depth - CASE_DEPTH_M - xy[2, 1] < AISLE_M or height < 1.8:
        return
    count = int((right - left - 0.12) / MODULE_M)
    centre = (left + right) / 2
    for index in range(count):
        x = centre + (index - (count - 1) / 2) * MODULE_M
        origin = a + axis * x + normal * depth
        for material, points, faces in display_module(use, (round(centre) + index) % 4):
            placed(meshes, material, points, faces, origin, axis, normal, floor)
