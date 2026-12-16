"""Fit a recessed shutter behind the level parking envelope of a loading bay."""

import numpy as np
import shapely

from .facade_geometry import members, placed
from .roller_gates import RollerGate, leaf_surface

GATE_DEPTH_M = 0.18


def draw_loading_gate(meshes, building, bay, floor, height, concrete):
    left, _, back_right, back_left = np.asarray(bay.exterior.coords)[:4]
    width = np.linalg.norm(back_right - back_left)
    along = (back_right - back_left) / width
    outward = (left - back_left) / np.linalg.norm(left - back_left)
    depth = GATE_DEPTH_M
    seat = shapely.Polygon(
        [
            back_left,
            back_right,
            back_right - depth * outward,
            back_left - depth * outward,
        ]
    )
    if not building.covers(seat):
        return False

    jamb = 0.35
    head = height - 0.28

    def draw(material, part):
        placed(meshes, material, *part, back_left, along, outward, floor)

    draw(concrete, members([[0, jamb], [width - jamb, width]], [[0, head]], -depth, 0))
    draw(concrete, members([[0, width]], [[head, height]], -depth, 0))
    draw(concrete, members([[jamb, width - jamb]], [[-0.08, 0]], -depth, 0))
    gap = 0.07
    draw(
        "painted iron",
        members(
            [[jamb, jamb + gap], [width - jamb - gap, width - jamb]],
            [[0, head]],
            -0.15,
            -0.035,
        ),
    )
    gate = RollerGate(width - 2 * (jamb + gap), head)
    leaf = leaf_surface(gate)
    draw(
        "painted bridge steel",
        (leaf["vertices"] + [jamb + gap, 0, -0.12], leaf["faces"]),
    )
    return True
