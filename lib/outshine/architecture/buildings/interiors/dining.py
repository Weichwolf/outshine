"""Window-side two-tops with opposing chairs and a clear aisle behind."""

from dataclasses import dataclass

import numpy as np

from outshine.materials.palette import PENDANT_DIFFUSER

from ..facade import members, placed
from .sideboard import COUNTER_DEPTH_M, draw_sideboard

DINING_USES = frozenset({"cafe", "restaurant", "beer", "fast_food"})
TABLE_HALF_SPAN = 1.04
AISLE_M = 0.95
SEATING_DEPTH_M = 1.05


PENDANT_BASE_M = 1.84
PENDANT_INTENSITY_CD = 300.0


@dataclass(frozen=True, slots=True)
class DiningPendant:
    position: tuple[float, float, float]


def table_centres(xy, windows, doorway):
    left, right, near, back = xy[0, 0], xy[1, 0], xy[0, 1], xy[2, 1]
    if near - back < SEATING_DEPTH_M + AISLE_M:
        return
    for x0, _, x1, _ in windows:
        centre = (x0 + x1) / 2
        if centre - left < TABLE_HALF_SPAN or right - centre < TABLE_HALF_SPAN:
            continue
        if (
            doorway is not None
            and doorway[0] - TABLE_HALF_SPAN < centre < doorway[2] + TABLE_HALF_SPAN
        ):
            continue
        yield centre


def draw_dining(
    meshes, xy, windows, doorway, a, axis, normal, bottom, floor, ceiling, lights
):
    centres = np.asarray(list(table_centres(xy, windows, doorway)))
    if not len(centres):
        return
    depth = xy[0, 1] - 0.60
    if xy[0, 1] - xy[2, 1] >= SEATING_DEPTH_M + AISLE_M + COUNTER_DEPTH_M:
        draw_sideboard(
            meshes,
            xy,
            centres,
            doorway,
            a,
            axis,
            normal,
            bottom + floor,
            ceiling - floor,
        )

    def fit(material, spans, heights, z0, z1):
        u = (centres[:, None, None] + np.asarray(spans)).reshape(-1, 2)
        part = members(u, np.asarray(heights) + floor, depth + z0, depth + z1)
        placed(meshes, material, *part, a, axis, normal, bottom)

    fit("painted iron", [[-0.24, 0.24]], [[0, 0.035]], -0.24, 0.24)
    fit("painted iron", [[-0.04, 0.04]], [[0.035, 0.705]], -0.04, 0.04)
    fit("interior joinery", [[-0.37, 0.37]], [[0.705, 0.75]], -0.37, 0.37)
    seats = np.array([[-0.82, -0.38], [0.38, 0.82]])
    uprights = np.array([[-0.82, -0.78], [0.78, 0.82]])
    legs = np.vstack((uprights, [[-0.42, -0.38], [0.38, 0.42]]))
    for z in (-0.21, 0.17):
        fit("painted iron", legs, [[0, 0.42]], z, z + 0.04)
        fit("painted iron", uprights, [[0.46, 0.72]], z, z + 0.04)
    fit("timber louvre", seats, [[0.42, 0.46]], -0.22, 0.22)
    fit("timber louvre", uprights, [[0.72, 0.88]], -0.22, 0.22)
    fit("painted iron", [[-0.012, 0.012]], [[2.04, ceiling - floor]], -0.012, 0.012)
    fit("painted iron", [[-0.20, 0.20]], [[PENDANT_BASE_M + 0.045, 2.04]], -0.20, 0.20)
    fit(
        PENDANT_DIFFUSER,
        [[-0.18, 0.18]],
        [[PENDANT_BASE_M, PENDANT_BASE_M + 0.045]],
        -0.18,
        0.18,
    )
    if lights is not None:
        height = bottom + floor + PENDANT_BASE_M - 0.025
        for centre in centres:
            seat = a + centre * axis + depth * normal
            lights.append(DiningPendant((*seat, height)))
