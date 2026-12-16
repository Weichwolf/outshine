"""Fit a screened mechanical room with maintenance access on a flat roof."""

from itertools import pairwise

import numpy as np
import shapely

from .facade_geometry import members, placed, rectangles, wall_panel
from .facade_layout import RELIEF_PIXELS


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
        if i != 3 or height >= 5:
            _plant_panels(meshes, a, b, bottom, height, view, door=i == 1)


def vent_banks(length, height):
    """Leave mullions between intake bays and a transom at the service floor."""
    count = max(2, int(np.ceil(length / 6)))
    edges = np.linspace(0.37, length - 0.37, count + 1)
    spans = np.column_stack((edges[:-1] + 0.18, edges[1:] - 0.18))
    rows = [[0.65, height - 0.55]]
    if height >= 5:
        rows = [[0.65, height / 2 - 0.22], [height / 2 + 0.22, height - 0.55]]
    return spans, rows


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
        spans, rows = vent_banks(length, height)
        panel("painted iron", spans, rows, 0, 0.04)
        distance = np.hypot(
            np.linalg.norm((a + b) / 2 - view.eye), bottom - view.elevation
        )
        if 0.18 * view.focal > distance * RELIEF_PIXELS:
            panel(
                "street trim",
                spans,
                [
                    [z, z + 0.055]
                    for lo, hi in rows
                    for z in np.arange(lo + 0.07, hi - 0.06, 0.18)
                ],
                0.04,
                0.17,
            )


def crown_shells(crowns, tops):
    """Batch the four screen faces, the top fascia and the roof of each plant room."""
    ring = np.stack([shapely.get_coordinates(c.plan)[:4] for c in crowns.values()])
    top = tops[list(crowns)]
    base = np.array([c.base for c in crowns.values()])

    def rim(level):
        return np.dstack((ring, np.broadcast_to(level[:, None], ring.shape[:2])))

    upper = rim(top)
    yield (
        "roof membrane",
        upper.reshape(-1, 3),
        np.arange(len(upper) * 4).reshape(-1, 4),
    )
    lip = rim(top - 0.45)
    for material, a, b in (
        ("roof coping", lip, upper),
        ("street trim", rim(base), lip),
    ):
        points = np.stack(
            (a, np.roll(a, -1, axis=1), np.roll(b, -1, axis=1), b), axis=2
        )
        yield (
            material,
            points.reshape(-1, 3),
            np.arange(points.size // 3).reshape(-1, 4),
        )

    grilles = []
    for outline, floor, height in zip(ring, base, top - base, strict=True):
        for edge in (0, 2, 3) if height >= 5 else (0, 2):
            a = outline[edge]
            delta = outline[(edge + 1) % 4] - a
            length = np.linalg.norm(delta)
            axis = delta / length
            normal = np.array([axis[1], -axis[0]])
            if a @ normal >= 0:
                continue
            u, z = rectangles(*vent_banks(length, height)).reshape(-1, 2).T
            grilles.append(np.c_[a + u[:, None] * axis + normal * 0.04, floor + z])
    if grilles:
        points = np.vstack(grilles)
        yield "painted iron", points, np.arange(len(points)).reshape(-1, 4)
