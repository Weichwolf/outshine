"""Fit an anchored longitudinal correction across shared walking and road panels."""

import numpy as np
import shapely
from scipy.sparse import csr_matrix, diags, eye, hstack, vstack

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .heights import _face_gradients
from .heights import grade_linprog as linprog

STATION_SPACING_M = 0.25
AREA_TOLERANCE_M2 = CONTACT_TOLERANCE_M**2


def walking_grade_bands(course, walk, width):
    xy = shapely.get_coordinates(course)
    direction = xy[-1] - xy[0]
    along = direction / np.linalg.norm(direction)
    heading = np.stack((along, along[::-1] * [-1, 1]))
    segments = np.stack((xy[:-1], xy[1:]), axis=1)
    steps = segments[:, 1] - segments[:, 0]
    lengths = np.linalg.norm(steps, axis=1)
    turning = abs(steps @ heading[1]) > lengths * 1e-7
    directions = steps[turning] / lengths[turning, None]
    bands = shapely.intersection(
        shapely.buffer(shapely.linestrings(segments[turning]), width / 2), walk
    )
    return (
        (walk, heading),
        *(
            (band, np.stack((u, u[::-1] * [-1, 1])))
            for band, u in zip(bands, directions, strict=True)
        ),
    )


def clip_grade_cells(areas, regions):
    region, face = shapely.STRtree(areas).query(regions, "intersects")
    return clip_grade_pairs(areas, regions, region, face)


def clip_grade_triangles(areas, regions):
    """Two triangles have a convex intersection, even at a near-coincident tip."""
    region, face, pieces = clip_grade_cells(areas, regions)
    # Roundoff at a thin tip can reverse adjacent crossings in the cut ring.
    invalid = ~shapely.is_valid(pieces)
    if invalid.any():
        pieces[invalid] = shapely.convex_hull(pieces[invalid])
    return region, face, pieces


def clip_grade_pairs(areas, regions, region, face):
    pieces = shapely.intersection(areas[face], regions[region])
    keep = shapely.area(pieces) > AREA_TOLERANCE_M2
    return region[keep], face[keep], pieces[keep]


def walk_needs_fit(surfaces, bands, limits):
    """Clip only faces whose constant grade could require correction."""
    for xyz, faces, panels in surfaces:
        slopes = _face_gradients(xyz[:, :2], faces, xyz[:, 2])
        for band, direction in bands:
            steep = np.any(abs(slopes @ direction.T) > limits, axis=1)
            if not steep.any():
                continue
            overlaps = shapely.intersection(panels[steep], band)
            if np.any(shapely.area(overlaps) > AREA_TOLERANCE_M2):
                return True
    return False


def _road_band_pairs(panels, bands):
    """Find positive-area overlaps of road triangles with station rectangles."""
    band, face = shapely.STRtree(panels).query(bands, "intersects")
    keep = np.zeros(len(face), dtype=bool)
    if len(face) >= 128:
        left, bottom, right, top = shapely.bounds(panels)[face].T
        x0, y0, x1, y1 = shapely.bounds(bands)[band].T
        # A triangle within the band's Y limits contains a similar copy
        # spanning the common X interval. Its area scales with width squared.
        # Leave a factor of four at the cutoff for roundoff and slivers.
        width = np.minimum(right, x1) - np.maximum(left, x0)
        lower = shapely.area(panels)[face] * width**2
        keep = (bottom >= y0) & (top <= y1) & (width > 0)
        keep &= lower > 4 * AREA_TOLERANCE_M2 * (right - left)**2
    check = ~keep
    if check.any():
        pieces = shapely.intersection(panels[face[check]], bands[band[check]])
        keep[check] = shapely.area(pieces) > AREA_TOLERANCE_M2
    return band[keep], face[keep]


def grade_intervals(
    stations,
    road,
    road_width,
    road_grade,
    approaches,
    walk_bands,
    limits,
):
    bands = shapely.box(stations[:-1], -road_width / 2, stations[1:], road_width / 2)
    road_xyz, road_faces, road_panels = road
    at, face = _road_band_pairs(road_panels, bands)
    grade = _face_gradients(road_xyz[:, :2], road_faces[face], road_xyz[:, 2])[:, 0]
    # Existing overshoots may remain, but the correction may never increase them.
    cap = np.maximum(road_grade, abs(grade))
    low = np.full(len(bands), -np.inf)
    high = np.full(len(bands), np.inf)
    np.maximum.at(low, at, -cap - grade)
    np.minimum.at(high, at, cap - grade)
    walk = walk_bands[0][0]
    reach = max(abs(walk.bounds[1]), abs(walk.bounds[3])) + road_width
    strips = shapely.box(stations[:-1], -reach, stations[1:], reach)
    for region, direction in walk_bands:
        cells = shapely.intersection(strips, region)
        for xyz, faces, areas in (road, *approaches):
            at, face, _ = clip_grade_cells(areas, cells)
            grades = _face_gradients(xyz[:, :2], faces[face], xyz[:, 2]) @ direction.T
            for gradient, control, limit in zip(
                grades.T, direction[:, 0], limits, strict=True
            ):
                if abs(control) <= 1e-10:
                    if np.any(abs(gradient) > limit):
                        return None
                    continue
                a, b = (-limit - gradient) / control, (limit - gradient) / control
                np.maximum.at(low, at, np.minimum(a, b))
                np.minimum.at(high, at, np.maximum(a, b))
    if not np.isfinite([low, high]).all() or np.any(low > high):
        return None
    return np.column_stack((low, high))


def fit_grade_correction(stations, bounds, change):
    widths = np.diff(stations)
    n = len(widths)
    m = n + 1
    derivative = diags((-1 / widths, 1 / widths), [0, 1], shape=(n, m), format="csr")
    difference = diags([-1.0, 1.0], [0, 1], shape=(n - 1, n), format="csr")
    ends = eye(n, format="csr")[[0, -1]]
    variation = vstack((difference, ends), format="csr") @ derivative
    steps = np.r_[(widths[1:] + widths[:-1]) / 2, widths[[0, -1]] / 2] * change
    identity = eye(m, format="csr")
    limits = vstack((variation, -variation, derivative, -derivative), format="csr")
    inequality = vstack(
        (
            hstack((limits, csr_matrix(limits.shape))),
            hstack((identity, -identity)),
            hstack((-identity, -identity)),
        ),
        format="csr",
    )
    weights = np.r_[widths[0], widths[1:] + widths[:-1], widths[-1]] / 2
    fit = linprog(
        np.r_[np.zeros(m), weights],
        A_ub=inequality,
        b_ub=np.r_[steps, steps, bounds[:, 1], -bounds[:, 0], np.zeros(2 * m)],
        bounds=[(0, 0), *([(None, None)] * (m - 2)), (0, 0), *([(0, None)] * m)],
        method="highs",
        options={"time_limit": 1.0},
    )
    return fit.x[:m] if fit.success else None
