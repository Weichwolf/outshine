"""Fit modular storage along solid room walls."""

from functools import lru_cache
from itertools import pairwise

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import MeshBuffers

from ..facade_geometry import members, placed
from . import FINISHED_FLOOR_M
from .curtains import HEM_RIPPLE_M, TRACK_OFFSET_M
from .placement import Furnishing
from .placement import placed as position

MODULE_M = 0.72
DEPTH_M = 0.34
BOARD_M = 0.025


def fit_bookcase(xy, ceiling):
    room = shapely.Polygon(xy)
    curtains = shapely.LineString(xy[[1, 0, 3]])
    height = ceiling - FINISHED_FLOOR_M - 0.05
    walls = [(xy[1], xy[2]), (xy[2], xy[3])]
    for a, b in sorted(walls, key=lambda edge: -np.linalg.norm(edge[1] - edge[0])):
        length = np.linalg.norm(b - a)
        tangent = (b - a) / length
        centre = (a + b) / 2 + 0.02 * np.array([-tangent[1], tangent[0]])
        for count in range(min(3, int(length / MODULE_M)), 0, -1):
            spec = Furnishing("bookcase", count * MODULE_M, DEPTH_M, height, 0.8)
            item = position(spec, centre, tangent, "bookcase")
            if all(
                room.contains_properly(item[key])
                and not curtains.dwithin(item[key], TRACK_OFFSET_M + HEM_RIPPLE_M)
                for key in ("footprint", "activity")
            ):
                return item
    return None


@lru_cache(maxsize=96)
def case_mesh(spec, variant):
    half = spec.width_m / 2
    count = round(spec.width_m / MODULE_M)
    top = spec.height_m
    base = 0.74
    edges = np.linspace(-half, half - BOARD_M, count + 1)
    uprights = np.column_stack((edges, edges + BOARD_M))
    bays = np.column_stack((edges[:-1] + BOARD_M, edges[1:]))
    levels = np.linspace(base, top - BOARD_M, round((top - base) / 0.37) + 1)
    shelves = np.column_stack((levels, levels + BOARD_M))
    parts = [
        (
            "interior joinery",
            *members([[-half, half]], [[0, base]], 0, DEPTH_M - 0.015),
        ),
        ("interior joinery", *members(uprights, [[base, top]], 0, DEPTH_M)),
        ("interior joinery", *members(bays, shelves, 0, DEPTH_M)),
        (
            "timber louvre",
            *members(bays, [[0.08, base - 0.02]], DEPTH_M - 0.015, DEPTH_M),
        ),
    ]
    for row, (low, high) in enumerate(pairwise(levels)):
        for column, (left, right) in enumerate(bays):
            style = (row * 3 + column + variant) % 5
            if style == 0:
                continue
            width = (right - left) * (0.3 + 0.14 * style)
            x = left if style % 2 else right - width
            # Group adjacent spines by finish and step the rows in depth.
            split = x + width * 0.6
            spans = [[x, split]]
            level = [[low + BOARD_M, high - 0.04 * (1 + style % 3)]]
            material = "book linen" if style < 3 else "book cloth"
            parts.append((material, *members(spans, level, 0.04, DEPTH_M - 0.04)))
            contrast = "book cloth" if material == "book linen" else "book linen"
            parts.append(
                (
                    contrast,
                    *members(
                        [[split, x + width]],
                        [[low + BOARD_M, high - 0.085]],
                        0.04,
                        DEPTH_M - 0.065,
                    ),
                )
            )
    batches = MeshBuffers()
    for part in parts:
        batches.add(*part)
    batches.pack()
    return batches


def draw_bookcase(meshes, item, bottom, row):
    tangent = item["tangent"]
    inward = np.array([-tangent[1], tangent[0]])
    for name, (points, faces) in case_mesh(item["spec"], row % 5).items():
        placed(
            meshes,
            name,
            points,
            faces,
            item["centre"],
            -tangent,
            inward,
            bottom + FINISHED_FLOOR_M,
        )


def draw_rear_bookcase(meshes, xy, openings, a, axis, normal, floor, headroom, seed):
    """Face a window while leaving floor-height openings clear."""
    left, right = xy[0, 0], xy[1, 0]
    back = xy[2, 1] + 0.02
    if seed % 3 == 0 or xy[0, 1] - back < DEPTH_M + 1.1:
        return False
    candidates = [
        (x0 + x1) / 2 for x0, sill, x1, _ in openings if sill > FINISHED_FLOOR_M
    ]
    if not candidates:
        return False
    centre = candidates[(seed >> 4) % len(candidates)]
    half = min(centre - left, right - centre) - 0.08
    for x0, sill, x1, _ in openings:
        if sill <= FINISHED_FLOOR_M:
            half = min(half, max(x0 - centre, centre - x1) - 0.12)
    count = min(int(2 * half / MODULE_M), 2 + ((seed >> 8) & 1))
    height = (1.50, 1.87, 2.24)[(seed >> 12) % 3]
    if count < 1 or height + 0.05 > headroom:
        return False
    spec = Furnishing("bookcase", count * MODULE_M, DEPTH_M, height, 0.8)
    anchor = a + centre * axis + back * normal
    for name, (points, faces) in case_mesh(spec, (seed >> 16) % 5).items():
        placed(meshes, name, points, faces, anchor, axis, normal, floor)
    return True
