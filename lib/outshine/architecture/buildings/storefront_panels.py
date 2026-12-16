"""Modular shopfront cladding and coordinated enamel finishes."""

import numpy as np


def trim_finish(use, seed):
    if use in ("restaurant", "fast_food"):
        palette = ("#713c32", "#4a5142", "#534038")
    elif use in ("pharmacy", "grocery"):
        palette = ("#23534f", "#356049", "#1c535e")
    elif use in ("cafe", "beer"):
        palette = ("#533c32", "#354752", "#733e35")
    else:
        palette = ("#324b60", "#354a43", "#413d52")
    return "green enamel " + palette[seed % len(palette)]


def _courses(low, high, count, gap):
    edges = np.linspace(low, high, count + 1)
    return np.column_stack((edges[:-1] + gap / 2, edges[1:] - gap / 2))


def clad_panel(add, use, seed, left, right, low, high):
    """Seat every finish on the same backing and keep the sign face flush."""
    width = right - left
    span = [[left, right]]
    height = [[low, high]]
    add("frame", span, height, 0, 0.025)
    if use in ("restaurant", "fast_food"):
        glaze = ("#b26246", "#b98756", "#a95539", "#b77051")[(seed >> 4) % 4]
        bays = _courses(left, right, round(width / 0.27), 0.009)
        rows = _courses(low, high, 8, 0.009)
        add("ivory enamel " + glaze, bays, rows[[0, 1, 2, 4, 5, 6, 7]], 0.025, 0.065)
        add("ivory enamel #e8d9bc", bays, rows[3:4], 0.025, 0.065)
    elif use == "pharmacy":
        add("ivory enamel #d5e2db", span, _courses(low, high, 4, 0.015), 0.025, 0.065)
    else:
        pitch = (0.09, 0.135, 0.18)[(seed >> 4) % 3]
        ribs = _courses(left, right, round(width / pitch), 0.018)
        add("timber louvre", ribs[::2], height, 0.025, 0.065)
        add("timber louvre", ribs[1::2], height, 0.025, 0.05)
