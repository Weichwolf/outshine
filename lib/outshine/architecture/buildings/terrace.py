"""Connect ribbon floors to clear roof walks and plant the perimeter."""

from itertools import pairwise
from zlib import crc32

import numpy as np
import shapely

from .balcony_bays import door_opening
from .balcony_planters import DEPTH, HEIGHT, WIDTH, planted_trough
from .facade import BAY_PITCH_M, RIBBON, draw_facade, placed
from .street_facade import opening_parts

PARAPET_WIDTH = DEPTH + 0.06


def terrace_opening(plan, walk, a, axis, normal, width, height):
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
            return opening
    return None


def draw_terrace_fronts(meshes, storey, walk, form, view):
    plan = shapely.orient_polygons(storey.plan)
    for ring in (plan.exterior, *plan.interiors):
        for a, b in pairwise(shapely.get_coordinates(ring)):
            width = np.linalg.norm(b - a)
            if width < 0.01:
                continue
            axis = (b - a) / width
            normal = np.array([axis[1], -axis[0]])
            opening = terrace_opening(
                plan, walk, a, axis, normal, width, form.top - storey.base
            )
            draw_facade(
                meshes,
                a,
                b,
                storey.base,
                form.top,
                view,
                grounded=False,
                bays=True,
                wall=form.wall,
                windows=RIBBON,
                wall_opening=shapely.box(*opening) if opening else None,
            )
            if opening:
                for material, points, faces in opening_parts(opening, "glass", True):
                    placed(
                        meshes, material, points, faces, a, axis, normal, storey.base
                    )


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
