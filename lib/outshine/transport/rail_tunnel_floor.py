"""Fit a smooth fixed-end rail profile within the emitted facet bounds."""

import numpy as np
from scipy.optimize import brentq

from .passage_pavement import section_grade_bounds

GRADE_ROUNDOFF = 1e-9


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
