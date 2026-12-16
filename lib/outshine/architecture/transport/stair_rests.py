"""Seat an intermediate rest over a retained walk on a straight ascent."""

from dataclasses import dataclass
from math import ceil

import numpy as np
import shapely

from outshine.geometry.face_windows import box_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import project_triangles

from .stairs import Stairway, stairway_from_treads
from .walk_clearance import WALK_FINISH_ALLOWANCE_M


@dataclass(frozen=True, slots=True, eq=False)
class RestFit:
    stair: Stairway
    extensions_mm: tuple[int, ...] = ()
    reason: str | None = None


def _crossing_panels(stair, surfaces):
    """Clip retained walk faces to the flight, interpolating every new corner."""
    low = np.r_[stair.sections.min(axis=(0, 1)), stair.heights[0]]
    high = np.r_[stair.sections.max(axis=(0, 1)), stair.heights[-1]]
    for v, f in surfaces:
        if not len(f):
            continue
        faces = box_faces(v, f, low, high)
        if not len(faces):
            continue
        cells = v[faces]
        panels = shapely.polygons(cells[:, :, :2])
        valid = shapely.area(panels) > CONTACT_TOLERANCE_M**2
        parts, ids = shapely.get_parts(
            shapely.intersection(panels[valid], stair.footprint), return_index=True
        )
        if len(parts):
            points, triangles = project_triangles(parts, cells[valid][ids])
            if len(triangles):
                yield points[triangles]


def fit_crossing_rest(stair, surfaces, end_reserve):
    """Extend a single rest by whole millimetres, preserving the goings."""
    rises = np.flatnonzero(np.diff(stair.heights) > 0) + 1
    breaks = np.flatnonzero(np.diff(rises) > 1)
    if len(breaks) != 1:
        return RestFit(stair)
    panels = list(_crossing_panels(stair, surfaces))
    if not panels:
        return RestFit(stair)
    corners = np.concatenate(panels).reshape(-1, 3)
    z = corners[:, 2]
    if np.ptp(z) > WALK_FINISH_ALLOWANCE_M:
        return RestFit(stair, reason="walk exceeds finish allowance")
    start, end = (np.array(p.point) for p in stair.ports)
    direction = (end - start) / np.linalg.norm(end - start)
    stations = (stair.sections.mean(axis=1) - start) @ direction
    span = (corners[:, :2] - start) @ direction
    lower, upper = rises[breaks[0] : breaks[0] + 2]
    # Each inner riser must lie outside every projected corner. With fixed
    # goings these are independent lower bounds on the two translations.
    tol = CONTACT_TOLERANCE_M
    left = max(0, ceil(1000 * (stations[lower] - span.min() + tol)))
    right = max(0, ceil(1000 * (span.max() - stations[upper] + tol)))
    shifts = left, right
    if (
        min(
            stations[rises[0]] - left / 1000,
            stations[-1] - stations[rises[-1]] - right / 1000,
        )
        < end_reserve
    ):
        return RestFit(stair, shifts, "insufficient end tread")
    # A finish must sit on or above the highest walk corner while adding
    # at most the finish allowance at the lowest. Intersect that interval
    # with the permitted rise on both runs before choosing the closest level.
    n, m = lower, len(stair.heights) - upper
    bottom, top = stair.heights[[0, -1]]
    low = max(z.max(), bottom + 0.10 * n, top - 0.20 * m)
    high = min(z.min() + WALK_FINISH_ALLOWANCE_M, bottom + 0.20 * n, top - 0.10 * m)
    if low > high:
        return RestFit(stair, shifts, "incompatible rest elevation")
    level = np.clip(stair.heights[lower], low, high)
    heights = np.full_like(stair.heights, level)
    heights[: lower + 1] = np.linspace(bottom, level, n + 1)
    heights[upper - 1 :] = np.linspace(level, top, m + 1)
    offsets = np.interp(
        stations,
        stations[[0, rises[0], lower, upper, rises[-1], -1]],
        [0, -left, -left, right, right, 0],
    )
    sections = stair.sections + offsets[:, None, None] * direction / 1000
    revised = stairway_from_treads(
        np.array([start, end]),
        np.concatenate((sections[:-1], sections[1:, ::-1]), axis=1),
        heights,
        stair.material,
    )
    if revised is None:
        return RestFit(stair, shifts, "invalid shifted panels")
    return RestFit(revised, shifts)
