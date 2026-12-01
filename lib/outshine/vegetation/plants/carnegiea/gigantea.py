"""Ribbed, stem-succulent silhouettes with independently curved shoots."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.tube_topology import close_rings

SAGUARO_TAXON = "outshine:taxon:wcvp:2701125"
SAGUARO = "saguaro"
SKIN = "saguaro skin"
SPINES = "saguaro areoles"
HEIGHT = (1.14, 3.12, 5.12, 7.15)
VARIANTS = 5
ARM_COUNTS = ((0, 0, 0, 0, 0), (0, 0, 0, 0, 0), (0, 1, 2, 1, 2), (1, 2, 3, 2, 4))

MATERIALS = {
    SKIN: PlantMaterial((0.133, 0.173, 0.06), 0.78),
    SPINES: PlantMaterial((0.295, 0.246, 0.142), 0.91),
}


def ribbed_shoot(centres, radius, ribs, phase, detailed):
    tangents = np.gradient(centres, axis=0)
    tangents /= np.linalg.norm(tangents, axis=1, keepdims=True)
    # Shoot centrelines lie in the radial plane before their azimuth rotation.
    lateral = np.broadcast_to((0.0, -1.0, 0.0), tangents.shape)
    normal = np.cross(lateral, tangents)
    segments = 4 if detailed else 2
    angle = np.arange(segments * ribs) * (2 * np.pi / (ribs * segments))
    progress = np.linspace(0, 1, len(radius))
    angle = angle[None, :] + phase + 0.026 * np.sin(progress[:, None] * 4.8)
    radial = (
        np.cos(angle)[..., None] * lateral[:, None, :]
        + np.sin(angle)[..., None] * normal[:, None, :]
    )
    profile = np.cos(np.arange(segments * ribs) * (2 * np.pi / segments))
    amplitude = 0.075 + 0.036 * np.sin(np.pi * progress)
    ribbed_radius = radius[:, None] * (1 + amplitude[:, None] * profile)
    surface = centres[:, None, :] + ribbed_radius[..., None] * radial
    return (
        close_rings(surface, radial, centres, tangents),
        surface[:, ::segments],
        radial[:, ::segments],
    )


def rounded_tip(t):
    shoulder = np.clip((1 - t) / 0.075, 0.035, 1)
    return np.sqrt(shoulder * (2 - shoulder))


def main_stem(length, thickness, lean, detailed):
    count = max(15, int(length * (6 if detailed else 2.5)))
    t = np.linspace(0, 1, count + 1)
    points = np.column_stack((lean * t**2, np.zeros_like(t), length * t))
    radius = thickness * np.interp(
        t, (0, 0.08, 0.57, 0.90, 1), (0.73, 0.95, 1, 0.92, 0.81)
    )
    return points, radius * rounded_tip(t)


def rising_arm(height, reach, rise, width, offset, detailed):
    count = max(16, int((reach + rise) * (7 if detailed else 3)))
    t = np.linspace(0, 1, count + 1)
    turn = 1 - (1 - t) ** 4
    sway = offset * np.maximum(t - 0.28, 0) ** 2
    lift = rise * t**2.0 - width * 0.27 * np.sin(2 * np.pi * t) * (1 - t) ** 2
    points = np.column_stack((reach * turn + sway, np.zeros_like(t), height + lift))
    radius = width * np.interp(t, (0, 0.13, 0.68, 0.95, 1), (0.75, 1, 0.96, 0.85, 0.76))
    return points, radius * rounded_tip(t)


def add_areoles(meshes, ribs, normals, rng):
    # Distribute small raised clusters along the ribs with independent offsets.
    target = np.linalg.norm(np.diff(ribs, axis=0), axis=2).mean(axis=1)
    distance = np.r_[0, np.cumsum(target)]
    for ridge, radial in zip(
        ribs.transpose(1, 0, 2), normals.transpose(1, 0, 2), strict=True
    ):
        offset = rng.uniform(0.012, 0.043)
        count = max(0, int((distance[-1] - offset - 0.025) / 0.043))
        station = offset + 0.043 * np.arange(count) + rng.uniform(-0.006, 0.006, count)
        if not len(station):
            continue
        centres = np.column_stack(
            [np.interp(station, distance, axis) for axis in ridge.T]
        )
        outward = np.column_stack(
            [np.interp(station, distance, axis) for axis in radial.T]
        )
        side = np.cross(outward, (0, 0, 1)) * 0.0039
        tip = centres + outward * rng.uniform(0.008, 0.029, (count, 1))
        lower = centres - (0, 0, 0.0055)
        vertices = np.stack((lower + side, lower - side, tip), axis=1)
        meshes.add(SPINES, vertices.reshape(-1, 3), np.arange(3 * count).reshape(-1, 3))


def shoot(meshes, centre, radius, ribs, rng, detailed, azimuth=0):
    areoles = np.random.default_rng(rng.integers(2**32))
    part, ridges, normals = ribbed_shoot(
        centre, radius, ribs, rng.uniform(0, 2 * np.pi), detailed
    )
    c, s = np.cos(azimuth), np.sin(azimuth)
    rotation = np.array(((c, s, 0), (-s, c, 0), (0, 0, 1)))
    meshes.add(SKIN, part["vertices"] @ rotation, part["faces"])
    if detailed:
        add_areoles(meshes, ridges @ rotation, normals @ rotation, areoles)


@cache
def saguaro(age, variant, detailed):
    rng = np.random.default_rng(65129 + 405 * age + 83 * variant)
    length = HEIGHT[age] * rng.uniform(0.91, 1.12)
    thickness = (0.079, 0.138, 0.208, 0.273)[age] * rng.uniform(0.91, 1.11)
    lean = rng.uniform(-0.16, 0.16) * min(length / 6, 1)
    ribs = (12, 14, 17, 20)[age] + variant % 3
    meshes = MeshBuffers()
    # Keep the broad geometry and poses identical across the two detail levels.
    arm_count = ARM_COUNTS[age][variant]
    bearing = rng.uniform(0, 2 * np.pi)
    arms = [
        (
            length * rng.uniform(0.49, 0.72),
            thickness * rng.uniform(3.5, 5.2),
            length * rng.uniform(0.16, 0.32),
            thickness * rng.uniform(0.47, 0.68),
            rng.uniform(-0.18, 0.46),
            bearing + index * 2.39996 + rng.uniform(-0.47, 0.47),
        )
        for index in range(arm_count)
    ]
    shoot(meshes, *main_stem(length, thickness, lean, detailed), ribs, rng, detailed)
    for height, reach, rise, width, offset, azimuth in arms:
        arm, radius = rising_arm(height, reach, rise, width, offset, detailed)
        arm[:, 0] += lean * (height / length) ** 2 * np.cos(azimuth)
        shoot(meshes, arm, radius, ribs - 2, rng, detailed, azimuth)
    return {
        name: (np.asarray(v, np.float32), np.asarray(f, np.int32))
        for name, (v, f) in meshes.items()
    }
