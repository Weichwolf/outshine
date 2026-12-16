"""Fit a screened mechanical room with maintenance access on a flat roof."""

from itertools import pairwise

import numpy as np
import shapely

from .facade import RELIEF_PIXELS, members, placed, wall_panel


def plant_footprint(plan, *, tower=False):
    walk = 2.0 if tower else 1.5
    if plan.area < (6 + 2 * walk) * (4 + 2 * walk):
        return None
    ring = shapely.orient_polygons(plan).exterior
    points = shapely.get_coordinates(ring)
    edges = np.diff(points, axis=0)
    lengths = np.linalg.norm(edges, axis=1)
    corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]])
    centre = np.array(plan.centroid.coords[0])
    # Try a central core, then the inside of a long wing around a courtyard.
    for i in np.argsort(-lengths, kind="stable")[:6]:
        if lengths[i] < 6:
            break
        x, y = edges[i] / lengths[i]
        axes = np.array([[x, y], [-y, x]])
        half = np.array([min(7, lengths[i] / 4, plan.area**0.5 / 5), 2.0])
        if tower:
            span = np.sqrt(plan.area)
            half = np.array([min(13, span * 0.30), min(8, span * 0.18)])
        half[0] = max(3, half[0])
        wing = points[i] + edges[i] / 2 + axes[1] * (half[1] + walk + 0.2)
        clearance = corners * (half + walk) @ axes
        for anchor in (centre, wing):
            if plan.contains_properly(shapely.Polygon(anchor + clearance)):
                return shapely.Polygon(anchor + corners * half @ axes)
    return None


def draw_plant_room(meshes, plan, bottom, top, view, wall):
    points = shapely.get_coordinates(plan)
    height = top - bottom
    for i, (a, b) in enumerate(pairwise(points)):
        wall_panel(meshes, a, b, bottom, top, wall)
        if i != 3:
            _plant_panels(meshes, a, b, bottom, height, view, door=i == 1)


def _plant_panels(meshes, a, b, bottom, height, view, *, door):
    length = np.linalg.norm(b - a)
    axis = (b - a) / length
    normal = np.array([axis[1], -axis[0]])

    def panel(material, spans, rows, depth, face):
        placed(
            meshes,
            material,
            *members(spans, rows, depth, face),
            a,
            axis,
            normal,
            bottom,
        )

    mid = length / 2
    if door:
        panel("frame", [[mid - 1, mid + 1]], [[0, 2.25]], 0, 0.05)
        panel(
            "street trim",
            [[mid - 0.92, mid - 0.02], [mid + 0.02, mid + 0.92]],
            [[0.04, 2.16]],
            0.05,
            0.09,
        )
    else:
        spans = [[0.55, mid - 0.18], [mid + 0.18, length - 0.55]]
        panel("frame", spans, [[0.65, height - 0.55]], 0, 0.04)
        distance = np.hypot(
            np.linalg.norm((a + b) / 2 - view.eye), bottom - view.elevation
        )
        if 0.18 * view.focal > distance * RELIEF_PIXELS:
            panel(
                "street trim",
                spans,
                [[z, z + 0.055] for z in np.arange(0.72, height - 0.61, 0.18)],
                0.04,
                0.17,
            )
