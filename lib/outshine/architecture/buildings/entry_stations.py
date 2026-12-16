"""Residential portal casings with a latch-side visitor station."""

import numpy as np
import shapely

from .facade_geometry import members, placed


def draw_entry_station(meshes, opening, clear, a, axis, normal, bottom, site):
    left, sill, right, head = opening
    jamb = 0.18
    outer = shapely.box(left - jamb, sill, right + jamb, head + 0.14)
    if not clear.covers(outer):
        return
    centre = right + jamb / 2
    finish = "green enamel " + ("#375750", "#465568", "#714534")[(site.seed >> 6) % 3]

    def panel(material, spans, rows, start, end):
        placed(
            meshes, material, *members(spans, rows, start, end), a, axis, normal, bottom
        )

    legs = [[left - jamb, left], [right, right + jamb]]
    panel("street trim", legs, [[sill, sill + 0.19]], 0, 0.055)
    panel(finish, legs, [[sill + 0.19, head]], 0, 0.048)
    panel(finish, [[left - jamb, right + jamb]], [[head, head + 0.14]], 0, 0.058)
    panel(
        "frame",
        [[centre - 0.075, centre + 0.075]],
        [[sill + 1.02, sill + 1.51]],
        0.048,
        0.07,
    )
    panel(
        "stainless steel",
        [[centre - 0.068, centre + 0.068]],
        [[sill + 1.03, sill + 1.50]],
        0.07,
        0.074,
    )
    panel(
        "frame",
        [[centre - 0.055, centre + 0.055]],
        [[sill + 1.33, sill + 1.48]],
        0.074,
        0.077,
    )
    panel(
        "stainless steel",
        [[centre - 0.046, centre + 0.046]],
        sill + np.arange(1.35, 1.46, 0.016)[:, None] + [0, 0.006],
        0.077,
        0.081,
    )
    labels = sill + np.arange(4)[:, None] * 0.064 + [1.05, 1.096]
    panel("ivory enamel", [[centre - 0.055, centre + 0.008]], labels, 0.074, 0.078)
    panel("frame", [[centre + 0.018, centre + 0.056]], labels, 0.074, 0.08)
    panel(
        "stainless steel",
        [[centre + 0.024, centre + 0.05]],
        labels + [0.01, -0.01],
        0.08,
        0.087,
    )
