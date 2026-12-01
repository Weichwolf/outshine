"""Shared yucca leaf ribbons and rosette geometry."""

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.woody_axis import woody_axis

JOSHUA_BARK = "joshua tree bark"


DEAD_LEAVES = "yucca dead leaves"


ROSETTE_FACES = np.array([[0, 3, 1], [1, 3, 4], [1, 4, 2], [2, 4, 5]])


GOLDEN_ANGLE = np.pi * (3 - np.sqrt(5))

MATERIALS = {
    DEAD_LEAVES: PlantMaterial((0.242, 0.169, 0.087), 0.93, transmission=0.13),
}


def unit(vector):
    return vector / np.linalg.norm(vector)


def leaf_ribbons(
    meshes, anchor, axis, name, rng, *, joshua, dry, detailed, soaptree=False
):
    """Folded, tapered leaves with outer blades turning away from the growth tip."""
    if soaptree:
        count = 246 if dry else 420
        size = (0.39, 0.89)
        widths = (0.0055, 0.013)
        skirt, spread = 0.54, 1.98
    elif joshua:
        count = 78 if dry else 169
        size, widths = (0.19, 0.37), (0.010, 0.020)
        skirt, spread = 0.29, 1.84
    else:
        count = 78 if dry else 92
        size, widths = (0.43, 0.91), (0.019, 0.044)
        skirt, spread = 0.25, 1.56
    angle = np.arange(count) * GOLDEN_ANGLE + rng.uniform(0, 2 * np.pi)
    layer = rng.uniform(0.05, 1.0, count)
    length = rng.uniform(*size, count)
    width = rng.uniform(*widths, count)
    if dry:
        direction = -rng.uniform(0.62, 1.52, count)
        base_height = -rng.uniform(0.04, skirt, count)
        length *= 0.88 if joshua else 0.72
    else:
        direction = np.pi / 2 - spread * layer
        base_height = 0.04 * (1 - layer)
    cross = unit(np.cross((0, 1, 0), axis))
    tangent = np.cross(axis, cross)
    radial = np.cos(angle)[:, None] * cross + np.sin(angle)[:, None] * tangent
    lateral = np.cross(axis, radial)
    stations = np.linspace(0, 1, 6 if detailed else 4)
    rest = stations[None, :]
    growth = (
        (0.015 + 0.040 * layer[:, None])
        + 0.073 * layer[:, None] * np.sin(0.5 * np.pi * rest)
        + np.cos(direction)[:, None] * length[:, None] * rest
    )
    droop = (0.15 + 0.21 * layer) if not joshua else (0.09 + 0.11 * layer)
    height = base_height[:, None] + length[:, None] * (
        np.sin(direction)[:, None] * rest - droop[:, None] * rest**2
    )
    centres = anchor + radial[:, None, :] * growth[..., None] + axis * height[..., None]
    half = 0.5 * width[:, None] * (0.52 + 1.22 * rest) * (1 - rest) ** 0.66
    half[:, -1] = 0.00018
    if not detailed:
        blade_step = 2 if soaptree else 3
        centres, radial, lateral, half = (
            values[::blade_step] for values in (centres, radial, lateral, half)
        )
        half *= 1.30 if soaptree else 1.50
    middle = centres + 0.39 * half[..., None] * radial[:, None, :]
    offset = half[..., None] * lateral[:, None, :]
    vertices = np.stack((centres - offset, middle, centres + offset), axis=2)
    stride = 3 * len(stations)
    rows = np.arange(len(vertices))[:, None, None, None] * stride
    segments = np.arange(len(stations) - 1)[None, :, None, None] * 3
    faces = rows + segments + ROSETTE_FACES
    meshes.add(name, vertices.reshape(-1, 3), faces.reshape(-1, 3))


def rosette(meshes, anchor, axis, rng, joshua, detailed):
    # Own random stream so foliage LOD does not change the axis network.
    leaves = np.random.default_rng(rng.integers(2**32))
    if joshua:
        woody_axis(
            meshes,
            (anchor - 0.27 * axis, anchor - 0.06 * axis, anchor + 0.037 * axis),
            0.037,
            0.055,
            leaves,
            stations=5,
            sides=8,
            wander=0.006,
            material=JOSHUA_BARK,
        )
    name = "joshua tree leaves" if joshua else "mojave yucca leaves"
    leaf_ribbons(
        meshes, anchor, axis, name, leaves, joshua=joshua, dry=False, detailed=detailed
    )
    leaf_ribbons(
        meshes,
        anchor,
        axis,
        DEAD_LEAVES,
        leaves,
        joshua=joshua,
        dry=True,
        detailed=detailed,
    )


def yucca_meshes(meshes):
    for name, (vertices, faces) in meshes.items():
        meshes[name] = np.asarray(vertices, np.float32), np.asarray(faces, np.int32)
    radius = max(
        np.linalg.norm(points[:, :2], axis=1).max() for points, _ in meshes.values()
    )
    return meshes, radius
