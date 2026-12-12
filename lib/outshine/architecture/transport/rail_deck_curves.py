"""Fit light rail between fixed bridge abutments, preserving both end tangents."""

import numpy as np
import shapely

from .horizontal import plan_horizontal_axis
from .rail_parameters import BALLAST_WIDTH, TRACK_HALF_WIDTH
from .rail_turnouts import (
    MINIMUM_TURN_RADIUS_M,
    PREFERRED_TURN_RADIUS_M,
    TURN_CHORD_ERROR_M,
)


def _combine_short_chords(xy):
    # Two same-direction turns can share one arc when their tangent cuts overlap.
    delta = np.diff(xy, axis=0)
    spans = np.linalg.norm(delta, axis=1)
    angles = np.diff(np.unwrap(np.arctan2(delta[:, 1], delta[:, 0])))
    cuts = MINIMUM_TURN_RADIUS_M * np.tan(np.abs(angles) / 2)
    knots = []
    skip = -1
    for i, point in enumerate(xy):
        if i == skip:
            continue
        if (
            0 < i < len(xy) - 2
            and cuts[i - 1] + cuts[i] > spans[i]
            and angles[i - 1] * angles[i] > 0
            and abs(angles[i - 1] + angles[i]) < np.pi / 2
        ):
            # Intersect the two outer tangents by the sine rule.
            reach = spans[i] * np.sin(angles[i]) / np.sin(angles[i - 1] + angles[i])
            point = point + reach * delta[i - 1] / spans[i - 1]
            skip = i + 1
        knots.append(point)
    return np.asarray(knots)


def deck_curve(axis, recipe, neighbours=()):
    """Use a circular alignment only where it preserves the available track clearance."""
    allowance = TRACK_HALF_WIDTH - BALLAST_WIDTH / 2
    xy = np.asarray(axis.coords)
    if len(xy) < 3 or np.any(np.linalg.norm(np.diff(xy, axis=0), axis=1) < 1e-7):
        return axis
    limits = [(other, min(axis.distance(other), BALLAST_WIDTH)) for other in neighbours]
    if any(gap < recipe.sleeper_length_m for _, gap in limits):
        return axis
    knots = _combine_short_chords(xy)
    corridor = axis.buffer(allowance)
    for radius in np.linspace(PREFERRED_TURN_RADIUS_M, MINIMUM_TURN_RADIUS_M, 3):
        try:
            curve, _ = plan_horizontal_axis(
                knots,
                {
                    "model": "circle",
                    "radius_m": radius,
                    "error_m": TURN_CHORD_ERROR_M,
                    "end_guard_m": recipe.sleeper_width_m / 2,
                    "maximum_shift_m": BALLAST_WIDTH / 2,
                },
            )
        except ValueError:
            continue
        fitted = shapely.LineString(curve)
        if (
            corridor.covers(fitted)
            and fitted.buffer(allowance).covers(axis)
            and all(fitted.distance(other) >= gap for other, gap in limits)
        ):
            return fitted
    return axis
