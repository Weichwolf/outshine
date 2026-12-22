"""Fit attic glazing and the room behind it below both roof slopes."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.materials.glazing import WINDOW_GLAZING

from .entrances import edge_frame
from .facade_geometry import clipped_wall, placed
from .facade_layout import RELIEF_M, RELIEF_PIXELS, RIBBON
from .facade_openings import draw_window_sill, opening_parts
from .interiors.window_views import (
    MAX_ROOM_DEPTH_M,
    ROOM_JAMB_M,
    draw_window_rooms,
    room_clearance,
)

JAMB_CLEARANCE_M = 0.25


@dataclass(frozen=True)
class GableWindow:
    a: np.ndarray
    b: np.ndarray
    opening: tuple
    face: shapely.Polygon
    room_plan: shapely.Polygon | None

    def pane(self, eave):
        """Close the exact wall opening at shell scale without a reveal."""
        left, sill, right, head = self.opening
        _, axis, _ = edge_frame(self.a, self.b)
        xy = self.a + np.array([left, right, right, left])[:, None] * axis
        return np.column_stack((xy, np.array([sill, sill, head, head]) + eave))


def fit_gable_window(footprint, a, b, crossing, plan, neighbours):
    width, tangent, normal = edge_frame(a, b)
    station = np.linalg.norm(crossing - a)
    knots = np.asarray(plan.section.knots)
    run = np.asarray(plan.section.axis_xy)
    rise = knots[1, 1] - plan.eave
    if rise < 1.8 or abs(tangent @ run) < 0.95:
        return
    ends = np.interp(np.array([a, b]) @ run, knots[:, 0], knots[:, 1]) - plan.eave
    face = None
    window = None
    for span, head in ((3.6, 2.3), (2.4, 2.1), (1.6, 1.85), (0.9, 1.35)):
        left, right = station - span / 2, station + span / 2
        opening = (left, 0.80, right, head)
        # The padded opening is axis-aligned. Its upper corners must both
        # clear the two straight slopes. Keep the exact check at a contact.
        pad = span / 2 + 0.22
        if pad > min(station, width - station) + 1e-9:
            continue
        clearance = rise - pad * max(
            (rise - ends[0]) / station, (rise - ends[1]) / (width - station)
        ) - (head + 0.22)
        if clearance < -1e-9:
            continue
        if neighbours:
            jambs = shapely.LineString([a + left * tangent, a + right * tangent])
            if any(jambs.dwithin(other, JAMB_CLEARANCE_M) for other in neighbours):
                continue
        if face is None:
            face = shapely.Polygon(
                [(0, 0), (width, 0), (width, ends[1]), (station, rise), (0, ends[0])]
            )
        if min(clearance, station - pad, width - station - pad) <= 1e-9 and not face.covers(
            shapely.box(*opening).buffer(0.22, join_style="mitre")
        ):
            continue
        # Check the deepest possible rear corners as well as the window jambs.
        local = np.array(
            [
                [x, -d]
                for d in (0, MAX_ROOM_DEPTH_M)
                for x in (left - ROOM_JAMB_M, right + ROOM_JAMB_M)
            ]
        )
        corners = a + local[:, :1] * tangent + local[:, 1:] * normal
        roof = np.interp(corners @ run, knots[:, 0], knots[:, 1])
        room = footprint if roof.min() >= plan.eave + 2.7 else None
        if window is None or room is not None:
            window = GableWindow(a, b, opening, face, room)
        if room is not None or rise < 2.7:
            break
    if window is None:
        return
    points, faces = clipped_wall(face, [shapely.box(*window.opening)])
    xy = a + points[:, :1] * tangent
    wall = np.column_stack((xy, points[:, 1] + plan.eave))
    return window, wall[faces].reshape(-1, 3)


def draw_gable_window(meshes, window, bottom, view):
    a, b = window.a, window.b
    _, axis, normal = edge_frame(a, b)
    opening = window.opening
    centre = a + axis * ((opening[0] + opening[2]) / 2)
    delta = np.asarray(view.eye) - centre
    distance = np.hypot(np.linalg.norm(delta), view.elevation - bottom - 1.5)
    relief = distance * RELIEF_PIXELS <= view.focal * RELIEF_M
    material = "glass"
    if relief and window.room_plan is not None and delta @ normal > 0:
        glazed = draw_window_rooms(
            meshes,
            [opening],
            a,
            axis,
            normal,
            bottom,
            2.6,
            window.room_plan,
            clearance=room_clearance(window.room_plan, a, b),
            family=RIBBON,
        )
        if glazed:
            material = WINDOW_GLAZING
    for name, vertices, faces in opening_parts(opening, material, relief):
        placed(meshes, name, vertices, faces, a, axis, normal, bottom)
    if relief:
        draw_window_sill(meshes, opening, window.face, a, axis, normal, bottom)
