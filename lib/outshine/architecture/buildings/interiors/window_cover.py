"""Keep the same linen coverage when a room becomes a single pane."""

from zlib import crc32

import numpy as np

from ..facade_layout import opening_axes

# Effective diffuse return through the pane with the cloth in shade.
LINEN_GLASS = "glass #978e7e"


def _encoded(keys):
    return np.rint(np.asarray(keys) * 100).astype("<i4")


def curtain_seed(left, right, normal, storey):
    key = (left, right, *normal, storey)
    return crc32(_encoded(key))


def roller_drop(seed):
    return 0.12 + 0.56 * ((seed >> 8) & 255) / 255


def gathers(seed):
    draw = 0.16 + 0.28 * ((seed >> 8) & 255) / 255
    balance = 0.05 * (((seed >> 16) & 255) / 127.5 - 1)
    return draw, balance


def covered_panes(points, repeat, normal, offset):
    """Partition complete local glass quads, including recessed and clipped runs."""
    panes = points.reshape(-1, 4, 3)

    pitch, rise = repeat.cell_size_m
    width = pitch * repeat.opening_width
    height = rise * repeat.opening_height
    centre = panes.mean(axis=1)[:, :2] + offset
    columns, floors = np.floor(centre / [pitch, rise]).astype(int).T
    u, _ = opening_axes(repeat)
    keys = np.empty((len(panes), 5))
    keys[:, :2] = u[columns]
    keys[:, 2:4] = normal
    keys[:, 4] = floors
    seeds = np.fromiter(map(crc32, _encoded(keys)), dtype=np.uint32, count=len(panes))
    active = seeds % 5 != 0
    if not active.any():
        return points, None
    clear = panes.copy()
    opening = panes[active]
    seeds = seeds[active]
    low = opening[:, 0, :2]
    high = opening[:, 2, :2]
    inset = ([width, height] - (high - low)) / 2
    if width > height:
        hem = high[:, 1] + inset[:, 1] - roller_drop(seeds) * height
        hem = np.clip(hem, low[:, 1], high[:, 1])
        cloth = opening.copy()
        cloth[:, :2, 1] = hem[:, None]
        clear[active, 2:, 1] = hem[:, None]
    else:
        draw, balance = gathers(seeds)
        left = low[:, 0] - inset[:, 0] + width * (draw + balance)
        right = high[:, 0] + inset[:, 0] - width * (draw - balance)
        edges = np.column_stack((left, right))
        edges = np.clip(edges, low[:, :1], high[:, :1])
        clear[active, :, 0] = edges[:, [0, 1, 1, 0]]
        a, b = opening.copy(), opening.copy()
        a[:, 1:3, 0] = edges[:, :1]
        b[:, ::3, 0] = edges[:, 1:]
        cloth = np.vstack((a, b))
    return clear.reshape(-1, 3), cloth.reshape(-1, 3)
