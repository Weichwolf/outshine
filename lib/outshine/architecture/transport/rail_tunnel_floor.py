"""Fit a smooth fixed-end rail profile within the emitted facet bounds."""

from dataclasses import replace

import numpy as np
import shapely
from scipy.optimize import brentq

from .passage_pavement import (
    pavement_ground_overlay,
    section_grade_bounds,
    triangle_weights,
)
from .rail_parameters import (
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
    RAIL_BORE_CLEARANCE_M,
)
from .road_tunnels import LINING_DEPTH, fit_floor, tunnel_surface

GRADE_ROUNDOFF = 1e-9


def overhead_floor_limits(pavement, vertices, faces, clearance):
    upper_triangles = vertices[faces]
    lower, upper, xy, lower_weights = pavement_ground_overlay(
        pavement, shapely.STRtree(shapely.polygons(upper_triangles[:, :, :2]))
    )
    triangles = upper_triangles[upper]
    weights = triangle_weights(triangles[:, :, :2], xy)
    ceiling = np.sum(weights * triangles[:, :, 2], axis=1) - clearance
    ballast = np.sum(pavement.offsets[lower] * lower_weights, axis=1)
    yield from zip(
        pavement.sections[lower], lower_weights, ceiling - ballast, strict=True
    )


def _upper_envelope(bounds, distance):
    left = np.minimum.accumulate(bounds - distance) + distance
    right = np.minimum.accumulate((bounds + distance)[::-1])[::-1] - distance
    return np.minimum(left, right)


def fit_context_floor(section, end_grades, *, grade, grade_change):
    """Fit steady grades and their transitions. Terrain cover is checked on the mesh."""
    station = section.station
    steps = np.diff(station)
    panels, gains, biases = section.pavement.longitudinal_grade_terms(section)
    bounds = section_grade_bounds(station, panels, gains, biases, grade=grade)
    if bounds is None:
        return None
    terminals = bounds[[0, -1]]
    if np.any(end_grades < terminals[:, 0]) or np.any(end_grades > terminals[:, 1]):
        return None
    bounds[[0, -1]] = np.asarray(end_grades)[:, None]
    midpoint = (station[1:] + station[:-1]) / 2
    reach = grade_change * (midpoint - midpoint[0])
    lower = -_upper_envelope(-bounds[:, 0], reach)
    upper = _upper_envelope(bounds[:, 1], reach)
    if np.any(lower > upper + GRADE_ROUNDOFF):
        return None
    start, end = section.pavement.prior[[0, -1]]
    rise = end - start

    def residual(steady_grade):
        return steps @ np.clip(steady_grade, lower, upper) - rise

    if residual(-grade) > 0 or residual(grade) < 0:
        return None
    steady_grade = brentq(residual, -grade, grade, xtol=1e-15)
    heights = np.r_[
        start, start + np.cumsum(steps * np.clip(steady_grade, lower, upper))
    ]
    heights[-1] = end
    rise_per_section = np.diff(heights)
    slope = rise_per_section / steps
    if (
        np.any(slope < bounds[:, 0] - GRADE_ROUNDOFF)
        or np.any(slope > bounds[:, 1] + GRADE_ROUNDOFF)
        or np.any(abs(np.diff(slope)) > np.diff(reach) + GRADE_ROUNDOFF)
        or np.any(
            abs(gains * rise_per_section[panels] + biases) > grade + GRADE_ROUNDOFF
        )
    ):
        return None
    return heights


def fit_bore_floor(
    section,
    terrain,
    first,
    last,
    terminal_minima,
    *,
    grade=MAXIMUM_RAIL_GRADE,
    floor_maxima=(),
    preferred_floor=None,
):
    prior = section.pavement.prior.copy()
    if preferred_floor is None:
        covered = np.flatnonzero(section.required)
        prior[covered[0] : covered[-1] + 2] -= RAIL_BORE_CLEARANCE_M + LINING_DEPTH
    else:
        prior[:] = preferred_floor
    prior[0] = first.elevation
    if last is not None:
        prior[-1] = last.elevation
    section = replace(section, pavement=replace(section.pavement, prior=prior))
    trials = [(None, None)]
    if any(minimum is not None for minimum in terminal_minima):
        trials.append(terminal_minima)
    for minima in trials:
        fit = fit_floor(
            section,
            (first.grade, None if last is None else -last.grade),
            terrain,
            None,
            (RAIL_BORE_CLEARANCE_M, RAIL_BORE_CLEARANCE_M),
            grade=grade,
            grade_change=MAXIMUM_GRADE_CHANGE,
            terminal_minima=minima,
            floor_maxima=floor_maxima,
        )
        if fit is not None:
            return tunnel_surface(section, *fit[:2])
    return None


def fit_covered_suffix(
    section,
    terrain,
    first,
    terminal_minima,
    *,
    last=None,
    grade=MAXIMUM_RAIL_GRADE,
    floor_maxima=(),
):
    fallback = fit_bore_floor(
        section,
        terrain,
        first,
        last,
        terminal_minima,
        grade=grade,
        floor_maxima=floor_maxima,
    )
    if fallback is None:
        return None
    lo = int(np.flatnonzero(section.coverable)[0])
    hi = fallback.covered[0]
    panels = np.arange(len(section.cells))
    for _ in range(5):
        if lo >= hi:
            break
        middle = (lo + hi) // 2
        earlier = replace(section, required=section.required | (panels >= middle))
        bore = fit_bore_floor(
            earlier,
            terrain,
            first,
            last,
            terminal_minima,
            grade=grade,
            floor_maxima=floor_maxima,
        )
        if bore is None:
            lo = middle + 1
        else:
            fallback = bore
            hi = bore.covered[0]
    return fallback
