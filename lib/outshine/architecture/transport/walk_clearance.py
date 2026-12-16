"""Prove unavoidable headroom conflicts near a fixed end of a graded walk."""

from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from math import floor, hypot

import numpy as np

from outshine.geometry.clearance_cut import clip_triangle_weights
from outshine.geometry.face_windows import box_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .grade_bounds import strip_run_mm, upper_mm

# Projected paint and tactile finishes sit up to 8 mm above their substrate.
WALK_FINISH_ALLOWANCE_M = 0.010
WALK_HEADROOM_M = 2.1


@dataclass(frozen=True, slots=True)
class HeadroomConflict:
    material: str
    triangle: tuple
    weights: tuple[float, float]
    run_upper_mm: int
    intrusion_mm: int


def _planes(a, b, run, radius, level, slope, height):
    """Inside each panel, allow both signs of grade and transverse offset."""
    direction = (b - a) / np.linalg.norm(b - a)
    side = np.array([-direction[1], direction[0]])
    yield *direction, 0.0, -direction @ a
    yield *-direction, 0.0, direction @ b
    for sign in (1, -1):
        normal = sign * side
        yield *normal, 0.0, radius - normal @ a
        # Both floor and ceiling recede with distance along and across.
        delta = -slope * (direction + normal)
        bias = -delta @ a - slope * run
        yield *delta, 1.0, bias - level - WALK_FINISH_ALLOWANCE_M
        yield *delta, -1.0, bias + level + height


def _prove(axis, level, width, slope2, height, name, triangle, weights):
    # Clipping only proposes a point. Reconstruct it exactly on this face.
    u, v = map(Fraction, weights)
    if min(u, v, 1 - u - v) <= 0:
        return None
    point = []
    for column in triangle.T:
        a, b, c = map(Fraction, column)
        point.append(a + u * (b - a) + v * (c - a))
    # A wall flush with the outer edge leaves the full width available.
    run = strip_run_mm(axis, point[:2], width - 2 * CONTACT_TOLERANCE_M)
    if run is None:
        return None
    travel = upper_mm(slope2 * Fraction(run, 1000) ** 2)
    dz = point[2] - Fraction(level)
    room = min(dz - Fraction(WALK_FINISH_ALLOWANCE_M), Fraction(height) - dz)
    margin = floor(1000 * (room - Fraction(CONTACT_TOLERANCE_M))) - travel
    if margin > 0:
        return HeadroomConflict(
            name, tuple(map(tuple, triangle.tolist())), weights, run, margin
        )
    return None


def _conflicts(nearby, axis, level, width, grade, crossfall, height):
    """Yield one unavoidable witness per material, in path order."""
    found = set()
    slope = hypot(grade, crossfall)
    slope2 = Fraction(grade) ** 2 + Fraction(crossfall) ** 2
    run = 0.0
    for a, b in pairwise(np.asarray(axis.coords)):
        length = np.linalg.norm(b - a)
        if length == 0:
            continue
        if 2 * slope * run >= height - WALK_FINISH_ALLOWANCE_M:
            break
        planes = np.array(list(_planes(a, b, run, width / 2, level, slope, height)))
        for name, triangles in nearby:
            if name in found:
                continue
            values = triangles @ planes[:, :3].T + planes[:, 3]
            possible = triangles[(values.max(axis=1) >= 0).all(axis=1)]
            for triangle in sorted(possible, key=lambda t: tuple(t.flat)):
                edges = triangle[1:] - triangle[0]
                if np.linalg.norm(np.cross(*edges)) <= CONTACT_TOLERANCE_M**2:
                    continue
                clipped = clip_triangle_weights(planes, triangle[0], edges)
                if clipped is None or not clipped.area:
                    continue
                witness = _prove(
                    axis,
                    level,
                    width,
                    slope2,
                    height,
                    name,
                    triangle,
                    clipped.centroid.coords[0],
                )
                if witness is not None:
                    found.add(name)
                    yield witness
                    break
        run += length


def headroom_conflicts(
    meshes, axes, level, width, grade, crossfall, height=WALK_HEADROOM_M
):
    """Share a finite face window across alternatives from the same port."""
    if not axes:
        return
    if (
        width <= 2 * CONTACT_TOLERANCE_M
        or grade <= 0
        or crossfall < 0
        or height <= WALK_FINISH_ALLOWANCE_M
    ):
        raise ValueError("Invalid walk clearance limits")
    origin = np.asarray(axes[0].coords[0])
    reach = (height - WALK_FINISH_ALLOWANCE_M) / (2 * hypot(grade, crossfall))
    low, high = (*origin - reach, level), (*origin + reach, level + height)
    nearby = []
    for name in sorted(meshes):
        vertices, faces = meshes[name]
        if len(faces):
            selected = box_faces(vertices, faces, low, high)
            if len(selected):
                nearby.append((name, vertices[selected]))
    for axis in axes:
        if not np.array_equal(axis.coords[0], origin):
            raise ValueError("Walk alternatives must share their fixed start")
        yield tuple(_conflicts(nearby, axis, level, width, grade, crossfall, height))
