"""Complement the camera's diffuse gather at a covered walk's threshold."""

import numpy as np
from shapely.geometry import Point

from outshine.world.view import DEFAULT_CLIP_NEAR_M

# A tangent of four captures 94% of the cosine-weighted hemisphere even
# before the corners of the square image are included.
TANGENT = 4.0
SIDE = 256


def portal_weight(world):
    if world.local is None or world.eye_height_m <= 0:
        return 0.0
    eye = Point(world.eye[:2])
    distance = min(
        (
            passage.corridor.distance(eye)
            for passage in world.local.architecture.covered_walks
            if passage.floor_m < world.eye[2] < passage.crown_m
        ),
        default=np.inf,
    )
    return max(0.0, 1.0 - distance / world.eye_height_m)


def floor_anchor(depth, normals, forward, up, height):
    """Find the visible tread roughly two eye heights ahead."""
    horizontal = np.linalg.norm(forward[:2])
    if horizontal == 0:
        return None
    ray = np.array([*forward[:2] / horizontal, -0.5])
    axial = ray @ forward
    if axial <= 0:
        return None
    v = (ray @ up) / ((up @ up) * axial)
    if abs(v) >= 1:
        return None
    rows, cols = depth.shape
    row = int((v + 1) * 0.5 * rows)
    normal = normals[row, cols // 2].astype(float) * (2 / 255) - 1
    if normal[2] <= np.linalg.norm(normal[:2]):
        return None
    z = depth[row, cols // 2]
    offset = (forward + (((row + 0.5) * 2 / rows) - 1) * up) * z
    if abs(offset[2] + height) > height * 0.5:
        return None
    return offset


def upward_projection(origin):
    matrix = np.array(
        [
            [1 / TANGENT, 0, 0, 0],
            [0, -1 / TANGENT, 0, 0],
            [0, 0, 1, -2 * DEFAULT_CLIP_NEAR_M],
            [0, 0, 1, 0],
        ]
    )
    matrix[:, 3] -= matrix[:, :3] @ origin
    return matrix


def hidden_irradiance(light, offset, radius, depth, forward, right, up):
    """Integrate only distant reflectors missing from the wide camera view."""
    side = len(light)
    step = 2 * TANGENT / side
    axis = (np.arange(side) + 0.5) * step - TANGENT
    x, y = np.meshgrid(axis, -axis)
    norm2 = 1 + x * x + y * y
    z = light[..., 3]
    far = z * np.sqrt(norm2) > radius
    rays = np.stack((x[far], y[far], np.ones(far.sum())), axis=1)
    points = offset + rays * z[far, None]
    axial = points @ forward
    projected = np.column_stack(
        (points @ right / (right @ right), points @ up / (up @ up))
    )
    outside = np.max(np.abs(projected), axis=1) >= axial
    h, w = depth.shape
    uv = 0.5 + 0.5 * projected[~outside] / axial[~outside, None]
    # Require foreground coverage even at silhouettes, where a single
    # nearest depth sample can count the direct source twice.
    px, py = (uv * [w, h] - 0.5).T
    ix = np.clip(np.floor(px).astype(int), 0, w - 2)
    iy = np.clip(np.floor(py).astype(int), 0, h - 2)
    hidden = outside.copy()
    hidden[~outside] = np.logical_and.reduce(
        [
            (depth[iy + j, ix + i] > 0)
            & (depth[iy + j, ix + i] < axial[~outside] * 0.95)
            for i in (0, 1)
            for j in (0, 1)
        ]
    )
    # Perspective solid angle times receiver cosine, divided by pi.
    weights = step**2 / (np.pi * norm2[far][hidden] ** 2)
    return weights @ light[far, :3][hidden]
