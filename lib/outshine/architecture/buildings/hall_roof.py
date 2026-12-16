"""Glazed rooflights seated between the primary hall frames."""

import numpy as np
import shapely

from outshine.materials.glazing import WINDOW_GLAZING

from .facade_geometry import face_grid, members
from .facade_layout import HALL_PITCH_M
from .interiors.hall import DECK_THICKNESS_M, hall_grid

PANEL_M = 1.25
CORNERS = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]])


def _layout(grid, bed, *, lantern, trim=0.0):
    origin, axis, inward, pitch, stations, start, end = grid
    depth = end - start
    rows = max(1, round(depth / ((2 if lantern else 1.5) * HALL_PITCH_M)))
    along = (stations + 0.5) * pitch
    across = start + (np.arange(rows) + 0.5) * depth / rows
    centres = origin + along[:, None, None] * axis + across[:, None] * inward
    if lantern:
        # Run alongside the main beams and leave alternate bays for services.
        axes = np.stack((inward, -axis))
        x, y = depth / rows * 0.36 - trim / 2, 1.20
    else:
        axes = np.stack((axis, inward))
        x, y = pitch * 0.27, 0.74
    clear = shapely.polygons(centres[:, :, None, :] + (CORNERS * [x + 1, y + 1]) @ axes)
    fits = shapely.covers(bed, clear)
    if lantern:
        skip = 1 if fits[::2].sum() >= fits[1::2].sum() else 0
        fits[skip::2] = False
    return centres[fits], axes, x, y


def draw_rooflights(meshes, plan, bed, deck):
    grid = hall_grid(plan)
    *_, stations, start, end = grid
    centres, axes, x, y = _layout(grid, bed, lantern=False)
    lantern = False
    if end - start >= 2 * HALL_PITCH_M and len(stations) >= 4:
        # Try one panel less before giving up the outer rows at parapets.
        for trim in (0.0, PANEL_M):
            strips, orientation, half_run, half_width = _layout(
                grid, bed, lantern=True, trim=trim
            )
            if len(strips) * half_run * half_width >= len(centres) * x * y:
                centres, axes, x, y = strips, orientation, half_run, half_width
                lantern = True
                break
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
    pane = CORNERS * [x, y]
    if lantern:
        _lantern(emit, frame, x, y)
    else:
        bars = np.array([-x / 2, 0, x / 2])[:, None] + [-0.03, 0.03]
        frame(bars, [[-y, y]], 0.17, 0.21)
        emit(WINDOW_GLAZING, np.column_stack((pane, np.full(4, 0.17))), face_grid(1))
    return shapely.MultiPolygon(shapely.polygons(centres[:, None, :] + pane @ axes))


def _lantern(emit, frame, x, y):
    eave, ridge = 0.21, 0.72
    panels = int(np.ceil(2 * x / PANEL_M))
    bars = np.linspace(-x, x, panels + 1)[:, None] + [-0.035, 0.035]
    for side in (-1, 1):
        pane = np.array([[-x, -y, eave], [x, -y, eave], [x, 0, ridge], [-x, 0, ridge]])
        pane[:, :2] *= side
        emit(WINDOW_GLAZING, pane, face_grid(1))
        points, faces = members(bars, [[-y, 0]], eave - 0.02, eave + 0.05)
        points[:, 2] += (points[:, 1] + y) * (ridge - eave) / y
        points[:, :2] *= side
        emit("frame", points, faces)
        end = np.array([[x, -y, eave], [x, y, eave], [x, 0, ridge]])
        end[:, :2] *= side
        emit("roof coping", end, np.array([[0, 1, 2]]))
    frame([[-x - 0.05, x + 0.05]], [[-0.065, 0.065]], ridge - 0.03, ridge + 0.07)
