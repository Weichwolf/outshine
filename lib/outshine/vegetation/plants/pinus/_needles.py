"""Shoot wood, grouped sprays and close needle geometry shared by pines."""

import numpy as np

from outshine.vegetation.plant_plan import AxisState
from outshine.vegetation.shoot_plan import normal_frame


def needle_ribbon(width, length):
    vertices = np.array(
        [
            [-0.2 * width, 0, 0],
            [0.2 * width, 0, 0],
            [-width, 0.44 * length, 0],
            [width, 0.44 * length, 0],
            [0, length, 0.16 * length],
        ]
    )
    return vertices, np.array([[0, 1, 2], [1, 3, 2], [2, 3, 4]])


def plan_needles(plant, stride):
    """Turn a stable sample of whole fascicles into physical needle ribbons."""
    rows = plant.tables(sum(plant.wood.axis_counts), sum(plant.needle_counts))
    groups, axes = rows["foliage_group_ids"], rows["foliage_axis_ids"]
    keep = (groups + (axes * np.uint64(0x9E3779B1))) % stride == 0
    needle = plant.needles[0]
    corners, faces = needle_ribbon(needle.radius, needle.length)
    frames = rows["foliage_frames"][keep]
    origins = rows["foliage_origins"][keep]
    scales = rows["foliage_scales"][keep]
    points = np.einsum("mj,nij->nmi", corners, frames)
    panels = points * scales[:, None, None] + origins[:, None, :]
    offsets = np.arange(len(panels), dtype=np.int32) * len(corners)
    return panels.reshape(-1, 3), (faces + offsets[:, None, None]).reshape(-1, 3)


def needle_mesh(
    shoots,
    seed,
    *,
    pattern,
    width,
    length,
    stride=3,
):
    """Sample physical needles to preserve the close silhouette of the sprays."""
    corners, pattern_faces = needle_ribbon(width, length)
    parts = []
    for index, (origin, vector) in enumerate(shoots):
        axis = AxisState(
            (),
            index,
            np.linalg.norm(vector),
            0.0,
            origin,
            normal_frame(vector, (0, 0, 1)),
            0.0,
            0.0,
        )
        rows = pattern.detail(axis, (0.0017, 0.0005), seed, 384)
        select = rows["group_ids"] % stride == index % stride
        frames = rows["frames"][select]
        origins = rows["origins"][select]
        sizes = rows["scales"][select]
        points = np.einsum("mj,nij->nmi", corners, frames)
        points = points * sizes[:, None, None] + origins[:, None, :]
        parts.append(points)
    panels = np.concatenate(parts, axis=0)
    offsets = np.arange(len(panels), dtype=np.int32) * len(corners)
    faces = (pattern_faces + offsets[:, None, None]).reshape(-1, 3)
    return panels.reshape(-1, 3), faces


def needle_sprays(shoots, seed):
    """Gather the short needles of a shoot into a pair of broken crown profiles."""
    starts, directions = np.asarray(shoots).transpose(1, 0, 2)
    frames = normal_frame(directions, (0, 0, 1))
    rng = np.random.default_rng(seed ^ 0x5F7B)
    axis = frames[:, :, 1]
    phase = rng.uniform(0, np.pi, len(starts))
    side, vertical = frames[:, :, 0], frames[:, :, 2]
    cross = np.cos(phase)[:, None] * side + np.sin(phase)[:, None] * vertical
    normal = np.cross(axis, cross)
    length = np.linalg.norm(directions, axis=1)
    centre = starts + rng.uniform(0.56, 0.78, (len(starts), 1)) * directions
    profile = np.array(
        [
            [-0.18, -0.5],
            [0.25, -0.42],
            [0.47, -0.14],
            [0.39, 0.22],
            [0.14, 0.5],
            [-0.30, 0.37],
            [-0.49, 0.04],
            [-0.39, -0.29],
        ]
    )
    width = (0.063 + 0.24 * length) * rng.uniform(0.75, 1.35, len(starts))
    length = (0.059 + 0.92 * length) * rng.uniform(0.85, 1.22, len(starts))
    contour = profile * rng.uniform(0.83, 1.14, (len(starts), len(profile), 1))
    midpoints = 0.5 * (contour + np.roll(contour, -1, axis=1))
    midpoints *= rng.uniform(0.53, 1.18, (*midpoints.shape[:2], 1))
    outline = np.stack((contour, midpoints), axis=2).reshape(len(starts), -1, 2)
    contour = np.pad(outline, ((0, 0), (0, 1), (0, 0)))
    boundary = contour.shape[1]
    centres = (
        centre[:, None, :]
        + length[:, None, None] * contour[:, :, 1, None] * axis[:, None, :]
    )
    offsets = width[:, None, None] * contour[:, :, 0, None]
    profiles = np.stack(
        (
            centres + offsets * cross[:, None, :],
            centres + 0.88 * offsets * normal[:, None, :],
        ),
        axis=1,
    ).reshape(-1, boundary, 3)
    edge = np.arange(boundary - 1)
    triangle = np.column_stack(
        (np.full_like(edge, boundary - 1), edge, np.roll(edge, -1))
    )
    indices = (
        triangle + (boundary * np.arange(len(profiles), dtype=np.int32))[:, None, None]
    )
    return profiles.reshape(-1, 3), indices.reshape(-1, 3)


def shoot_wood(shoots):
    origins, directions = np.asarray(shoots).transpose(1, 0, 2)
    frames = normal_frame(directions, (0, 0, 1))
    angle = np.arange(3) * (2 * np.pi / 3)
    radial = (
        np.cos(angle)[None, :, None] * frames[:, None, :, 0]
        + np.sin(angle)[None, :, None] * frames[:, None, :, 2]
    )
    base = origins[:, None, :] + 0.0017 * radial
    tips = (origins + directions)[:, None, :] + 0.00045 * radial
    vertices = np.concatenate((base, tips), axis=1)
    triangles = np.array(
        [
            [0, 3, 1],
            [1, 3, 4],
            [1, 4, 2],
            [2, 4, 5],
            [2, 5, 0],
            [0, 5, 3],
            [0, 1, 2],
            [3, 5, 4],
        ]
    )
    faces = triangles + (6 * np.arange(len(shoots), dtype=np.int32))[:, None, None]
    return vertices.reshape(-1, 3), faces.reshape(-1, 3)
