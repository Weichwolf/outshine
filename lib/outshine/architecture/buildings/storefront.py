"""Recessed storefronts with a timber surround and enamel wayfinding."""

import numpy as np
import shapely

from .building_use import STOREFRONT_USES
from .entrances import APPROACH_WIDTH_M
from .facade import SILL_MARGIN_M, members, placed

DISPLAY_SILL_M = 0.32
PANEL_BASE_M = 0.16
JAMB_CLEARANCE_M = 0.02


def _symbol(use):
    """Orthogonal strokes in a one-metre design square."""
    if use == "pharmacy":
        yield [[-0.095, 0.095]], [[-0.31, 0.31]]
        yield [[-0.31, -0.095], [0.095, 0.31]], [[-0.095, 0.095]]
    elif use in ("shop", "gift", "sports"):
        yield [[-0.26, 0.26]], [[-0.29, 0.08]]
        yield [[-0.15, -0.09], [0.09, 0.15]], [[0.08, 0.22]]
        yield [[-0.15, 0.15]], [[0.22, 0.28]]
    elif use == "grocery":
        yield [[-0.32, 0.32]], [[0.02, 0.08]]
        yield [[-0.26, 0.26]], [[-0.24, -0.18]]
        yield (
            [[x - 0.028, x + 0.028] for x in (-0.23, -0.115, 0, 0.115, 0.23)],
            [[-0.18, 0.02]],
        )
        yield [[-0.17, -0.11], [0.11, 0.17]], [[0.08, 0.26]]
    elif use == "cafe":
        yield [[-0.27, 0.15]], [[-0.15, 0.12]]
        yield [[-0.32, 0.24]], [[-0.24, -0.20]]
        yield [[0.15, 0.26]], [[-0.095, -0.05], [0.065, 0.11]]
        yield [[0.26, 0.30]], [[-0.095, 0.11]]
        yield [[-0.16, -0.12], [-0.02, 0.02]], [[0.18, 0.31]]
    elif use == "beer":
        yield [[-0.24, 0.12]], [[-0.29, 0.12], [0.16, 0.26]]
        yield [[0.12, 0.25]], [[-0.19, -0.14], [0.03, 0.08]]
        yield [[0.25, 0.30]], [[-0.19, 0.08]]
    else:
        yield [[-0.18, -0.12], [0.12, 0.18]], [[-0.32, 0.06]]
        yield [[-0.26, -0.04]], [[0.02, 0.10]]
        yield [[-0.26, -0.22], [-0.17, -0.13], [-0.08, -0.04]], [[0.10, 0.31]]
        yield [[0.075, 0.18]], [[0.06, 0.31]]


def draw_storefront(meshes, entry, openings, clear, a, axis, normal, bottom):
    if entry is None or entry.public_use not in STOREFRONT_USES:
        return
    door = next(
        (rect for rect, name, detail in openings if name == "entrance door" and detail),
        None,
    )
    if door is None:
        return
    left, sill, right, head = door
    free = clear.difference(
        shapely.union_all(
            [
                shapely.box(*rect).buffer(SILL_MARGIN_M, join_style="mitre")
                for rect, name, _ in openings
                if name != "entrance door"
            ]
        )
    )

    def add(material, spans, levels, start, end):
        placed(
            meshes,
            material,
            *members(spans, levels, start, end),
            a,
            axis,
            normal,
            bottom,
        )

    foot = sill + JAMB_CLEARANCE_M
    if free.covers(shapely.box(left - 0.12, foot, right + 0.12, head + 0.12)):
        jambs = [[left - 0.12, left], [right, right + 0.12]]
        add("green enamel", jambs, [[foot, head]], 0, 0.085)
        add(
            "green enamel",
            [[left - 0.12, right + 0.12]],
            [[head, head + 0.12]],
            0,
            0.085,
        )
    display_balance = sum(
        (x1 - x0) * (1 if x0 >= right else -1)
        for (x0, base, x1, _), name, _ in openings
        if name == "glass" and base == DISPLAY_SILL_M
    )
    signed = False
    for side in (-1, 1) if display_balance < 0 else (1, -1):
        edge = entry.station + side * (APPROACH_WIDTH_M / 2 + 0.035)
        low, high = sill + PANEL_BASE_M, head + 0.12
        for width in (1.08, 0.81, 0.54):
            x0, x1 = sorted((edge, edge + side * width))
            if free.covers(shapely.box(x0, low, x1, high)):
                break
        else:
            continue
        add("frame", [[x0, x1]], [[low, high]], 0, 0.025)
        count = round(width / 0.09)
        ribs = np.linspace(x0, x1, count, endpoint=False)[:, None] + [0.009, 0.081]
        add("timber louvre", ribs, [[low, high]], 0.025, 0.065)
        if signed:
            continue
        size = min(0.66, width - 0.08)
        x = (x0 + x1) / 2
        z = sill + 1.56
        half = size / 2
        add(
            "green enamel", [[x - half, x + half]], [[z - half, z + half]], 0.065, 0.105
        )
        for spans, levels in _symbol(entry.public_use):
            add(
                "ivory enamel",
                x + np.asarray(spans) * size,
                z + np.asarray(levels) * size,
                0.105,
                0.117,
            )
        signed = True
