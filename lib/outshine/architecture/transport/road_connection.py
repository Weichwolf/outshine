"""Bounded tangent connections between selected road ports."""

from math import ceil

import numpy as np
import shapely
from numpy.polynomial import Polynomial
from scipy.interpolate import CubicSpline
from shapely.ops import substring

from .buried_road import MAXIMUM_SECTIONS

RAMP_RADIUS_M = 22.5
ALIGNMENT_ERROR_M = 0.025


def _interior_roots(polynomial):
    roots = polynomial.roots()
    return [float(r.real) for r in roots if abs(r.imag) < 1e-9 and 0 < r.real < 1]


def _within_radius(vx, vy, radius):
    velocity2 = vx * vx + vy * vy
    speed_tests = np.array([0, 1, *_interior_roots(velocity2.deriv())])
    if np.min(velocity2(speed_tests)) <= 1e-9:
        return False
    turn = vx * vy.deriv() - vy * vx.deriv()
    derivative = 2 * turn.deriv() * velocity2 - 3 * turn * velocity2.deriv()
    samples = np.array([0, 1, *_interior_roots(derivative)])
    return np.max(abs(turn(samples)) / velocity2(samples) ** 1.5) <= 1 / radius


def cubic_road_connection(entry, exit, *, handles, minimum_radius_m, error_m):
    left, first = np.asarray(entry, dtype=float)
    right, last = np.asarray(exit, dtype=float)
    directions = np.array([first, last])
    unit = np.linalg.norm(directions, axis=1)
    length = np.linalg.norm(right - left)
    settings = (*handles, minimum_radius_m, error_m, length, *unit)
    if not np.isfinite(settings).all() or min(settings) <= 0:
        return None
    left_tangent, right_tangent = directions / unit[:, None]
    a = left + handles[0] * length * left_tangent
    b = right - handles[1] * length * right_tangent
    control = np.stack([left, a, b, right])
    edges = np.diff(control, axis=0)
    coefficients = 3 * np.stack(
        [edges[0], 2 * (edges[1] - edges[0]), edges[2] - 2 * edges[1] + edges[0]]
    )
    vx, vy = (Polynomial(col) for col in coefficients.T)
    if not _within_radius(vx, vy, minimum_radius_m):
        return None
    acceleration = 6 * np.max(np.linalg.norm(np.diff(edges, axis=0), axis=1))
    intervals = max(1, ceil(np.sqrt(acceleration / (8 * error_m))))
    if intervals > 255:
        return None
    t = np.linspace(0.0, 1.0, intervals + 1)[:, None]
    u = 1 - t
    xy = u**3 * left + 3 * u**2 * t * a + 3 * u * t**2 * b + t**3 * right
    axis = shapely.LineString(xy)
    return axis if axis.is_simple and not axis.is_ring else None


def spline_road_connection(stations, points, tangents, *, minimum_radius_m, error_m):
    stations, points, tangents = map(np.asarray, (stations, points, tangents))
    if not (
        stations.ndim == 1
        and 2 <= len(stations) <= MAXIMUM_SECTIONS
        and points.shape == (len(stations), 2)
        and tangents.shape == (2, 2)
        and np.isfinite(stations).all()
        and np.isfinite(points).all()
        and np.isfinite(tangents).all()
        and np.isfinite((minimum_radius_m, error_m)).all()
        and min(minimum_radius_m, error_m) > 0
        and np.all(np.diff(stations) > 0)
    ):
        return None
    unit = np.linalg.norm(tangents, axis=1)
    if np.any(unit <= 1e-9):
        return None
    first, last = tangents / unit[:, None]
    curve = CubicSpline(stations, points, bc_type=((1, first), (1, last)))
    sections = []
    count = 1
    for i, length in enumerate(np.diff(stations)):
        x, y = (
            Polynomial(coefficients[::-1] * length ** np.arange(4))
            for coefficients in curve.c[:, i].T
        )
        if not _within_radius(x.deriv(), y.deriv(), minimum_radius_m):
            return None
        acceleration = np.linalg.norm(curve(stations[i : i + 2], 2), axis=1).max()
        intervals = max(1, ceil(length * np.sqrt(acceleration / (8 * error_m))))
        count += intervals
        if count > MAXIMUM_SECTIONS:
            return None
        sections.append(np.linspace(stations[i], stations[i + 1], intervals + 1)[:-1])
    axis = shapely.LineString(curve(np.r_[*sections, stations[-1]]))
    return axis if axis.is_simple and not axis.is_ring else None


def _axis_point(axis, station):
    return np.asarray(axis.interpolate(station).coords[0])


def axis_direction(axis, station):
    return _axis_point(axis, station + 0.2) - _axis_point(axis, station - 0.2)


def divert_road_axis(axis, station, first, last, shift):
    if not 0 < first < station < last < axis.length:
        return None
    tangent = axis_direction(axis, station)
    speed = np.linalg.norm(tangent)
    if speed <= 1e-9:
        return None
    offset = shift * tangent[::-1] * [1, -1] / speed
    points = np.array(
        [
            _axis_point(axis, first),
            _axis_point(axis, station) + offset,
            _axis_point(axis, last),
        ]
    )
    distances = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    curve = spline_road_connection(
        distances,
        points,
        np.stack((axis_direction(axis, first), axis_direction(axis, last))),
        minimum_radius_m=RAMP_RADIUS_M,
        error_m=ALIGNMENT_ERROR_M,
    )
    if curve is None:
        return None
    return shapely.LineString(
        [
            *substring(axis, 0, first).coords,
            *curve.coords[1:],
            *substring(axis, last, axis.length).coords[1:],
        ]
    )
