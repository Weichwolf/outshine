"""Fit a directional road beside an opposing lane and parallel footways."""

from math import ceil, cos, pi

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import diags, vstack

from .bridge_approach import APPROACH_REACH

PARALLEL_COSINE = cos(pi / 8)
MAXIMUM_LATERAL_SLOPE = 0.18
MINIMUM_SHIFT_RADIUS_M = 45.0
OFFSET_STEP_M = 0.05
ALIGNMENT_TIME_LIMIT_S = 0.25


def _positions(axis, stations):
    return shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))


def _directions(axis, stations, step):
    delta = _positions(axis, stations + step) - _positions(
        axis, np.maximum(0, stations - step)
    )
    length = np.linalg.norm(delta, axis=1)[:, None]
    return np.divide(delta, length, out=np.zeros_like(delta), where=length > 0)


def _offset_limits(points, directions, normal, opposite, walks, width):
    offsets = np.linspace(0, width, 1 + ceil(width / OFFSET_STEP_M))
    xy = shapely.get_coordinates(points)
    candidates = shapely.points(
        xy[:, None, :] + normal[:, None, :] * offsets[None, :, None]
    )
    available = shapely.distance(candidates, opposite) >= width
    checks = []
    for sidewalk, sidewalk_width in walks:
        along = shapely.line_locate_point(sidewalk, points)
        tangent = _directions(sidewalk, along, width / 2)
        parallel = (np.abs(np.sum(directions * tangent, axis=1)) >= PARALLEL_COSINE) & (
            shapely.distance(points, sidewalk) < 2 * width
        )
        if parallel.any():
            clearance = (width + sidewalk_width) / 2
            available[parallel] &= (
                shapely.distance(candidates[parallel], sidewalk)
                >= clearance + OFFSET_STEP_M
            )
            checks.append((sidewalk, clearance, parallel[:-1] & parallel[1:]))
    if not available.any(axis=1).all():
        return None
    end = len(offsets) - 1 - np.argmax(available[:, ::-1], axis=1)
    indices = np.arange(len(offsets))
    blocked = (~available) & (indices < end[:, None])
    start = 1 + np.where(blocked, indices, -1).max(axis=1)
    fixed = [0, 1, -2, -1]
    if (start[fixed] != 0).any():
        return None
    end[fixed] = 0
    return np.column_stack((offsets[start], offsets[end])), checks


def fit_roadside_alignment(course, opposite, walks, width):
    length = course.length
    if width <= 0 or not 2 * width <= length <= 2 * APPROACH_REACH or opposite.is_empty:
        return None
    stations = np.linspace(0, length, max(4, 1 + ceil(length / max(0.75, width / 4))))
    count = len(stations)
    interval = stations[1]
    points = shapely.line_interpolate_point(course, stations)
    xy = shapely.get_coordinates(points)
    headings = _directions(course, stations, interval / 2)
    normals = headings[:, ::-1] * [1, -1]
    neighbours = _positions(opposite, shapely.line_locate_point(opposite, points))
    side = np.sign(np.median(np.sum((neighbours - xy) * normals, axis=1)))
    if not side:
        return None
    normals *= side
    nearby = [(walk, span) for walk, span in walks if walk.dwithin(course, 2 * width)]
    limits_and_checks = _offset_limits(
        points, headings, normals, opposite, nearby, width
    )
    if limits_and_checks is None:
        return None
    bounds, checks = limits_and_checks
    slope = diags((-1.0, 1.0), (0, 1), shape=(count - 1, count))
    bend = diags((1.0, -2.0, 1.0), (0, 1, 2), shape=(count - 2, count))
    limits = np.r_[
        np.full(2 * (count - 1), interval * MAXIMUM_LATERAL_SLOPE),
        np.full(2 * (count - 2), interval**2 / MINIMUM_SHIFT_RADIUS_M),
    ]
    fitted = linprog(
        np.ones(count),
        A_ub=vstack((slope, -slope, bend, -bend), format="csc"),
        b_ub=limits,
        bounds=bounds,
        method="highs",
        options={"time_limit": ALIGNMENT_TIME_LIMIT_S},
    )
    if not fitted.success:
        return None
    positions = xy + normals * fitted.x[:, None]
    positions[[0, -1]] = np.asarray(course.coords)[[0, -1]]
    result = shapely.LineString(positions)
    if not result.is_simple or result.distance(opposite) < width:
        return None
    segments = shapely.linestrings(np.stack((positions[:-1], positions[1:]), axis=1))
    if any(
        np.any(shapely.distance(segments[parallel], sidewalk) < clearance)
        for sidewalk, clearance, parallel in checks
    ):
        return None
    return result
