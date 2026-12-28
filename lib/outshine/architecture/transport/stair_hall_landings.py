"""Fit adjoining flights to shared landings without moving their tread edges."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import PASSAGE_WIDTH_M

from .stair_guards import COMPACT_POST_WIDTH_M
from .stairs import GROUND_LANDING_M, receiving_walks


def _lower_side(stair, end, other):
    a, b = stair.sections[[0, 1] if end == 0 else [-1, -2]]
    side = np.argmin(shapely.distance(shapely.points(a), other))
    return np.array([a[side], b[side]])


def _join(stair, end, side, seam, level):
    # Insert the same two vertices into both rims. Return to the original
    # edge outside the opening so the handrails still follow both flights.
    points = shapely.get_coordinates(stair.treads[end])[:-1]
    if len(points) != 4:
        return None
    i = np.linalg.norm(points - side[0], axis=1).argmin()
    points = np.roll(points, -i, axis=0)
    if not np.array_equal(points[1], side[1]):
        points = points[[0, 3, 2, 1]]
    if not np.array_equal(points[:2], side):
        return None
    delta = side[1] - side[0]
    u = delta / np.linalg.norm(delta)
    shoulders = side[0] + np.outer(
        (seam - side[0]) @ u + COMPACT_POST_WIDTH_M * np.array([-0.5, 0.5]), u
    )
    ring = np.vstack((side[0], shoulders[0], seam, shoulders[1], points[1:]))
    treads = stair.treads.copy()
    treads[end] = shapely.set_precision(shapely.Polygon(ring), 1e-6)
    return replace(
        with_landing_level(stair, end, level),
        treads=treads,
        footprint=shapely.union_all(treads),
    )


def with_landing_level(stair, end, level):
    """Scale rises about the locked port, preserving all intermediate rests."""
    ports = list(stair.ports)
    ports[end] = replace(ports[end], elevation=level)
    fixed = ports[-1 if end == 0 else 0].elevation
    scale = (level - fixed) / (stair.heights[end] - fixed)
    heights = fixed + (stair.heights - fixed) * scale
    heights[stair.heights == stair.heights[end]] = level
    return replace(stair, heights=heights, ports=tuple(ports))


def shared_landing_level(stairs, *, upper=False, bounds=(-np.inf, np.inf)):
    """Minimize the largest end displacement within the shared rise interval."""
    low, high = bounds
    levels = []
    for stair in stairs:
        z = stair.heights
        rises = np.diff(z)
        rises = rises[rises != 0]
        if not len(rises) or not (np.all(rises > 0) or np.all(rises < 0)):
            return None
        top, toe = max(z[0], z[-1]), min(z[0], z[-1])
        fractions = abs(rises) / (top - toe)
        least, most = 0.10 / fractions.min(), 0.20 / fractions.max()
        if upper:
            low, high = max(low, toe + least), min(high, toe + most)
            levels.append(top)
        else:
            low, high = max(low, top - most), min(high, top - least)
            levels.append(toe)
    # A single feasible height can round to opposite sides of a shared bound.
    if high < low <= high + 1e-10:
        return (low + high) / 2
    if low <= high and levels:
        return float(np.clip((min(levels) + max(levels)) / 2, low, high))


def _pair(first, second, hall):
    stairs = (first, second)
    ends = [0 if s.heights[0] < s.heights[-1] else -1 for s in stairs]
    toes = [s.treads[k] for s, k in zip(stairs, ends, strict=True)]
    sides = [
        _lower_side(first, ends[0], toes[1]),
        _lower_side(second, ends[1], toes[0]),
    ]
    along = sides[0][1] - sides[0][0]
    along /= np.linalg.norm(along)
    spans = np.array(sides) @ along
    if np.any(np.diff(spans, axis=1) < GROUND_LANDING_M):
        return None
    start, stop = spans[:, 0].max(), spans[:, 1].min()
    inset = COMPACT_POST_WIDTH_M
    if stop - start < PASSAGE_WIDTH_M + 3 * inset:
        return None
    stations = np.array([start + inset, stop - inset])
    rims = [
        a + np.outer((stations - lo) / (hi - lo), b - a)
        for (a, b), (lo, hi) in zip(sides, spans, strict=True)
    ]
    # Close only the rounding gap left by millimetre width fitting.
    if np.max(np.linalg.norm(rims[0] - rims[1], axis=1)) > 0.001:
        return None
    seam = np.mean(rims, axis=0)
    level = shared_landing_level(stairs)
    if level is None:
        return None
    fitted = [
        _join(s, k, side, seam, level)
        for s, k, side in zip(stairs, ends, sides, strict=True)
    ]
    if any(s is None for s in fitted):
        return None
    a, b = (s.treads[k] for s, k in zip(fitted, ends, strict=True))
    contact = a.intersection(b)
    if (
        contact.geom_type == "LineString"
        and contact.length >= PASSAGE_WIDTH_M
        and hall.covers(a.union(b))
    ):
        return fitted


def share_hall_landings(stairs, passages, features, reserved):
    halls = [p for p in passages if len(p.ground_branches) == 2]
    if not halls or len(stairs) < 2:
        return []
    joined = []
    lower = [min(s.ports, key=lambda p: p.elevation).point for s in stairs]
    fixed = {pt for pt, *_ in receiving_walks(features, set(lower))}
    for hall in halls:
        indices = [
            i
            for i, point in enumerate(lower)
            if hall.corridor.contains(shapely.Point(point))
        ]
        if len(indices) != 2 or any(lower[i] in fixed for i in indices):
            continue
        i, j = indices
        if not all(
            any(
                line.boundary.dwithin(shapely.Point(lower[k]), CONTACT_TOLERANCE_M)
                for k in indices
            )
            for line in hall.ground_branches
        ):
            continue
        if pair := _pair(stairs[i], stairs[j], hall.corridor):
            area = shapely.union_all([s.footprint for s in pair])
            if not reserved.intersects(area) and not any(
                area.intersects(s.footprint)
                for k, s in enumerate(stairs)
                if k not in indices
            ):
                stairs[i], stairs[j] = pair
                joined.append((hall, pair))
    return joined
