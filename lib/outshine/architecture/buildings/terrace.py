"""Connect ribbon floors to clear roof walks and plant the perimeter."""

from itertools import pairwise
from zlib import crc32

import numpy as np
import shapely

from .balcony_bays import door_opening
from .balcony_planters import DEPTH, HEIGHT, WIDTH, planted_trough
from .building_envelope import FACE_EPSILON_M
from .facade import draw_facade
from .facade_geometry import placed, wall_panel
from .facade_layout import BAY_PITCH_M, RIBBON
from .interiors.corner_rooms import CornerRooms
from .sunshades import BLADE_PITCH_M, timber_pergola

PARAPET_WIDTH = DEPTH + 0.06


def terrace_column(plan, walk, a, axis, normal, width, height):
    bays = round(width / BAY_PITCH_M)
    if bays < 2:
        return None
    pitch = width / bays
    for col in sorted(range(bays), key=lambda i: abs(i + 0.5 - bays / 2)):
        opening = door_opening((col + 0.5) * pitch, height)
        ends = a + np.outer([opening[0], opening[2]], axis)
        for side, area in ((normal, walk), (-normal, plan)):
            landing = shapely.Polygon(
                np.vstack((ends + side * 0.001, ends[::-1] + side * 1.1))
            )
            if not area.covers(landing):
                break
        else:
            return col
    return None


def terrace_pergola(walk, a, axis, normal, width, height, door, occupied, view):
    """Span the door and adjacent bays where the walk permits it."""
    count = round(width / BAY_PITCH_M)
    pitch = width / count
    bearing = height - 0.30
    head = max(door_opening(0, height)[3], height * (1 + RIBBON.height) / 2)
    if bearing - 0.12 < head + 0.1:
        return None
    centre = a + axis * ((door + 0.5) * pitch)
    for radius in range(min(door, count - door - 1, 1), -1, -1):
        half = (radius + 0.5) * pitch - 0.12
        ends = centre + np.outer([-half, half], axis)
        for depth in (2.1, 1.65, 1.2, 0.9):
            shade = shapely.Polygon(
                np.vstack((ends + normal * 0.001, ends[::-1] + normal * depth))
            )
            if not walk.covers(shade) or any(
                shade.intersects(other) for other in occupied
            ):
                continue
            occupied.append(shade)
            if np.linalg.norm(centre - view.eye) >= view.focal * BLADE_PITCH_M:
                return None
            supports = np.linspace(-half, half, 2 * radius + 2)
            supports[0] += 0.12
            supports[-1] -= 0.12
            arms = supports[:, None] + [-0.05, 0.05]
            return centre, timber_pergola(half, depth, bearing, arms)
    return None


def draw_terrace_fronts(meshes, storey, walk, form, view, *, deck=None):
    deck = form.top if deck is None else deck
    plan = shapely.orient_polygons(storey.plan)
    occupied = []
    for ring_index, ring in enumerate((plan.exterior, *plan.interiors)):
        corners = CornerRooms(plan) if ring_index == 0 else None
        for side, (a, b) in enumerate(pairwise(shapely.get_coordinates(ring))):
            width = np.linalg.norm(b - a)
            if width <= FACE_EPSILON_M:
                continue
            axis = (b - a) / width
            normal = np.array([axis[1], -axis[0]])
            door = terrace_column(
                plan, walk, a, axis, normal, width, deck - storey.base
            )
            if door is not None and (
                shade := terrace_pergola(
                    walk,
                    a,
                    axis,
                    normal,
                    width,
                    form.top - storey.base,
                    door,
                    occupied,
                    view,
                )
            ):
                centre, parts = shade
                for material, points, faces in parts:
                    placed(
                        meshes,
                        material,
                        points,
                        faces,
                        centre,
                        axis,
                        normal,
                        storey.base,
                    )
            if deck < form.top:
                wall_panel(meshes, a, b, deck, form.top, form.wall)
            draw_facade(
                meshes,
                a,
                b,
                storey.base,
                deck,
                view,
                grounded=False,
                bays=True,
                wall=form.wall,
                windows=RIBBON,
                terrace_door=door,
                room_footprint=plan,
                corners=corners,
                side=side,
            )
        if corners is not None:
            corners.draw(meshes)


def draw_terrace_troughs(meshes, footprint, parapet, top, site, view):
    if site is None or site.planting is None:
        return
    reach = view.focal * WIDTH / 12
    for i, (a, b) in enumerate(
        pairwise(shapely.get_coordinates(shapely.orient_polygons(footprint).exterior))
    ):
        width = np.linalg.norm(b - a)
        count = int(width / BAY_PITCH_M)
        if count < 2:
            continue
        axis = (b - a) / width
        normal = np.array([axis[1], -axis[0]])
        for col in range(count):
            seed = crc32(f"{site.seed}/terrace/{i}/{col}".encode())
            if seed % 4 == 0:
                continue
            centre = a + (col + 0.5) * width / count * axis - PARAPET_WIDTH / 2 * normal
            if (
                np.hypot(np.linalg.norm(centre - view.eye), top - view.elevation)
                > reach
            ):
                continue
            rows = 1 + ((seed >> 2) % 3 == 0)
            for j in range(rows):
                anchor = centre + (j - (rows - 1) / 2) * (WIDTH + 0.06) * axis
                ends = anchor + np.outer([-0.5, 0.5], axis * WIDTH)
                bed = shapely.Polygon(
                    np.vstack(
                        (ends - normal * DEPTH / 2, ends[::-1] + normal * DEPTH / 2)
                    )
                )
                if parapet.covers(bed):
                    for material, points, faces in planted_trough(
                        site.planting, (seed >> 8) + j, np.array([0, HEIGHT, 0])
                    ):
                        placed(
                            meshes, material, points, faces, anchor, axis, normal, top
                        )
