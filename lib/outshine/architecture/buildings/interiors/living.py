"""Modular seating facing the balcony, with a clear approach from the slider."""

from functools import lru_cache
from itertools import product

import numpy as np
from scipy.spatial import ConvexHull

from outshine.geometry.mesh_buffers import MeshBuffers

from ..facade_geometry import members, placed

BAY_M = 0.68
ARM_M = 0.12
SOFA_M = 0.90
TABLE_M = 1.74
APPROACH_M = 1.05


@lru_cache(maxsize=3)
def _cushion(width, height, depth):
    """Round the eight corners with a common radius, preserving the fitted bounds."""
    radius = 0.045
    corners = np.array(list(product((-1, 1), repeat=3)))
    arc = np.array(list(product((0.0, 1.0), repeat=3))[1:])
    arc /= np.linalg.norm(arc, axis=1, keepdims=True)
    half = np.array([width, height, depth]) / 2
    points = half + (corners[:, None, :] * (half - radius + radius * arc)).reshape(
        -1, 3
    )
    hull = ConvexHull(points)
    faces = hull.simplices.copy()
    a, b, c = points[faces].transpose(1, 0, 2)
    reverse = np.einsum("ij,ij->i", np.cross(b - a, c - a), a - half) < 0
    faces[reverse] = faces[reverse, ::-1]
    return points, faces


@lru_cache(maxsize=16)
def suite(count, table, variant):
    mesh = MeshBuffers()
    timber = "interior joinery"
    fabric = ("pine canvas", "ochre canvas", "awning canvas", "awning canvas")[variant]
    accent = "pine canvas" if variant & 1 else "ochre canvas"
    half = count * BAY_M / 2
    outer = half + ARM_M
    edges = np.linspace(-half, half, count + 1)
    cushions = np.column_stack((edges[:-1] + 0.008, edges[1:] - 0.008))
    feet = [[-outer + 0.07, -outer + 0.13], [outer - 0.13, outer - 0.07]]
    for depth in (0.14, 0.75):
        mesh.add(timber, *members(feet, [[0, 0.15]], depth, depth + 0.06))
    mesh.add(timber, *members([[-outer, outer]], [[0.15, 0.25]], 0.09, 0.89))
    arms, faces = _cushion(ARM_M, 0.37, 0.80)
    for x in (-outer, half):
        mesh.add(fabric, arms + [x, 0.25, 0.09], faces)
    seat, seat_faces = _cushion(BAY_M - 0.016, 0.19, SOFA_M - 0.30)
    back, back_faces = _cushion(BAY_M - 0.016, 0.69, 0.18)
    inclined = back.copy()
    inclined[:, 2] -= back[:, 1] * 0.14
    for lo, _ in cushions:
        mesh.add(fabric, seat + [lo, 0.25, 0.30], seat_faces)
        mesh.add(fabric, inclined + [lo, 0.25, 0.12], back_faces)
    if table:
        span = half * 0.75
        legs = [[-span + 0.05, -span + 0.09], [span - 0.09, span - 0.05]]
        for depth in (1.36, 1.65):
            mesh.add("frame", *members(legs, [[0, 0.36]], depth, depth + 0.04))
        mesh.add(timber, *members([[-span, span]], [[0.36, 0.40]], 1.31, TABLE_M))

    # Wall-mounted fabric panels follow the seat modules.
    mesh.add(timber, *members(cushions, [[1.24, 2.06]], 0, 0.035))
    for i, (lo, hi) in enumerate(cushions):
        finish = accent if i == variant % count else "awning canvas"
        mesh.add(
            finish, *members([[lo + 0.025, hi - 0.025]], [[1.265, 2.035]], 0.035, 0.05)
        )
    mesh.pack()
    return mesh


def draw_living_room(meshes, xy, sliders, a, axis, normal, floor, headroom, seed):
    left, right = xy[0, 0], xy[1, 0]
    back = xy[2, 1]
    usable = xy[0, 1] - back - APPROACH_M
    if usable < SOFA_M or headroom < 2.16:
        return False
    count = min(3, int((right - left - 2 * (ARM_M + 0.08)) / BAY_M))
    if count < 2:
        return False
    margin = count * BAY_M / 2 + ARM_M + 0.08
    centre = np.clip(sliders[seed % len(sliders)], left + margin, right - margin)
    anchor = a + centre * axis + back * normal
    furniture = suite(count, usable >= TABLE_M, (seed >> 4) % 4)
    for material, (points, faces) in furniture.items():
        placed(meshes, material, points, faces, anchor, axis, normal, floor)
    return True
