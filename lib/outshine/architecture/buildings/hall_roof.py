"""Glazed rooflights seated between the primary hall frames."""

import numpy as np
import shapely

from outshine.materials.palette import WINDOW_GLAZING

from .facade import HALL_PITCH_M, face_grid, members
from .interiors.hall import DECK_THICKNESS_M, hall_grid


def draw_rooflights(meshes, plan, bed, deck):
    origin, axis, inward, pitch, stations, start, end = hall_grid(plan)
    axes = np.stack((axis, inward))
    rows = max(1, round((end - start) / (1.5 * HALL_PITCH_M)))
    along = (stations + 0.5) * pitch
    across = start + (np.arange(rows) + 0.5) * (end - start) / rows
    centres = (
        origin + np.stack(np.meshgrid(along, across), axis=-1).reshape(-1, 2) @ axes
    )
    x, y = pitch * 0.27, 0.74
    corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]])
    clear = shapely.polygons(centres[:, None, :] + (corners * [x + 1, y + 1]) @ axes)
    centres = centres[shapely.covers(bed, clear)]
    if not len(centres):
        return None
    offsets = np.column_stack((centres, np.full(len(centres), deck)))

    def emit(name, points, faces):
        points[:, :2] = points[:, :2] @ axes
        indices = np.arange(len(centres))[:, None, None] * len(points)
        meshes.add(
            name,
            (offsets[:, None, :] + points).reshape(-1, 3),
            (indices + faces).reshape(-1, 3),
        )

    def frame(spans, levels, low, high):
        emit("frame", *members(spans, levels, low, high))

    frame(
        [[-x - 0.10, -x], [x, x + 0.10]],
        [[-y - 0.10, y + 0.10]],
        -DECK_THICKNESS_M,
        0.21,
    )
    frame([[-x, x]], [[-y - 0.10, -y], [y, y + 0.10]], -DECK_THICKNESS_M, 0.21)
    bars = np.array([-x / 2, 0, x / 2])[:, None] + [-0.03, 0.03]
    frame(bars, [[-y, y]], 0.17, 0.21)
    pane = corners * [x, y]
    emit(WINDOW_GLAZING, np.column_stack((pane, np.full(4, 0.17))), face_grid(1))
    return shapely.MultiPolygon(shapely.polygons(centres[:, None, :] + pane @ axes))
