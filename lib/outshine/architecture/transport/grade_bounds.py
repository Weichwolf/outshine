"""Necessary conditions for a continuous graded strip with a fixed side contact."""

from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from math import ceil, floor, isqrt

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M


def upper_mm(squared):
    """Round the square root of an exact squared distance in metres upward."""
    return 1 + isqrt(ceil(squared * 1000**2) - 1) if squared else 0


@dataclass(frozen=True, slots=True)
class ContactBound:
    run_upper_mm: int
    rise_lower_mm: int
    minimum_run_mm: int
    deficit_mm: int


def strip_run_mm(axis, point, width):
    """Upper bound along the centreline then across a flat-ended panel."""
    x, y = map(Fraction, point)
    radius2 = Fraction(width) ** 2 / 4
    run = 0
    for a, b in pairwise(axis.coords):
        u, v = map(Fraction, a)
        dx, dy = Fraction(b[0]) - u, Fraction(b[1]) - v
        length2 = dx**2 + dy**2
        if not length2:
            continue
        dot = (x - u) * dx + (y - v) * dy
        offset2 = ((x - u) * dy - (y - v) * dx) ** 2 / length2
        if 0 <= dot <= length2 and offset2 <= radius2:
            run += upper_mm(dot**2 / length2) + upper_mm(offset2)
            return run
        run += upper_mm(length2)
    return None


def contact_bound(axis, elevation, contact, width, grade, crossfall):
    """Follow the axis to a perpendicular section, then cross to the fixed point.

    Return no bound outside the flat-ended strips. The gradient norm allows
    arbitrary changes in bearing, including along the transverse segment.
    """
    if width <= 0 or grade <= 0 or crossfall < 0:
        raise ValueError("Invalid width or slope limits")
    run = strip_run_mm(axis, contact[:2], width)
    if run is None:
        return None
    z = Fraction(contact[2])
    limit2 = Fraction(grade) ** 2 + Fraction(crossfall) ** 2
    rise = max(
        Fraction(0),
        abs(z - Fraction(elevation)) - 2 * Fraction(CONTACT_TOLERANCE_M),
    )
    minimum = isqrt(floor(1000**2 * rise**2 / limit2))
    allowed = upper_mm(limit2 * Fraction(run, 1000) ** 2)
    return ContactBound(
        run, floor(1000 * rise), minimum, max(0, floor(1000 * rise) - allowed)
    )
