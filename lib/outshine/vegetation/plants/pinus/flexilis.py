"""Open, irregular crowns of Pinus flexilis with five-needle fascicles."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.needle_pattern import NeedlePattern
from outshine.vegetation.plant_levels import GOLDEN_ANGLE
from outshine.vegetation.woody_axis import woody_axis

from ._needles import needle_mesh, needle_sprays, shoot_wood

LIMBER_PINE_TAXON = "outshine:taxon:wcvp:379971"
LIMBER_PINE_PROFILE = "limber-pine-1"
BARK = "limber pine bark"
NEEDLES = "limber pine needles"
FASCICLES = NeedlePattern(
    spacing=0.013,
    group_size=5,
    first=0.28,
    pitch=0.76,
    spread=0.21,
    short_length=0.002,
    scale_variation=0.27,
)

MATERIALS = {
    BARK: PlantMaterial((0.15, 0.135, 0.116), 0.91, detail="spruce bark"),
    NEEDLES: PlantMaterial((0.072, 0.136, 0.063), 0.73, transmission=0.16),
}


def pine_limb(meshes, start, tip, bearing, thickness, rng, shoots):
    span = np.linalg.norm(tip[:2] - start[:2])
    delta = tip - start
    controls = (
        start,
        start + 0.32 * delta - [0, 0, 0.14 * span],
        tip - 0.22 * delta - [0, 0, 0.19 * span],
        tip,
    )
    limb = woody_axis(
        meshes, controls, thickness, 0.008, rng, stations=11, sides=8,
        wander=0.076 * span, material=BARK,
    )
    for i, t in enumerate(np.linspace(0.34, 0.98, 6)):
        point = limb(t)
        angle = bearing + (-1) ** i * rng.uniform(0.39, 1.46)
        length = rng.uniform(0.29, 0.57) + 0.24 * span * (1 - t)
        delta = length * np.array([np.cos(angle), np.sin(angle), rng.uniform(0.22, 0.66)])
        branch = woody_axis(
            meshes, (point, point + 0.46 * delta - [0, 0, 0.07 * length], point + delta),
            thickness * (0.33 - 0.17 * t), 0.0027, rng, stations=6, sides=6,
            wander=0.062 * length, material=BARK,
        )
        for u in np.linspace(0.29, 1, 6):
            origin = branch(u)
            for side in (-1, 1):
                heading = angle + side * rng.uniform(0.22, 1.34)
                spray = rng.uniform(0.18, 0.38) * np.array(
                    [np.cos(heading), np.sin(heading), rng.uniform(0.35, 0.91)]
                )
                shoots.append((origin, spray))


def pine_axes(meshes, variant, rng):
    height = (2.45, 3.95, 5.45, 6.95)[variant]
    spread = (1.04, 1.71, 2.34, 2.83)[variant]
    girth = (0.095, 0.158, 0.205, 0.283)[variant]
    lean = spread * rng.uniform(-0.63, 0.63, 2)
    trunk = woody_axis(
        meshes,
        ((0, 0, -0.29), (*(-0.23 * lean), 0.25 * height),
         (*lean, 0.57 * height), (*(0.67 * lean), 0.97 * height)),
        girth, 0.019, rng, stations=20, sides=13, trunk=True,
        wander=0.095 * spread, material=BARK,
    )
    shoots = []
    phase = rng.uniform(0, 2 * np.pi)
    levels = np.r_[np.linspace(0.20, 0.88, 9) + rng.uniform(-0.033, 0.033, 9), 0.97]
    for i, level in enumerate(levels):
        base = trunk(level)
        angle = phase + GOLDEN_ANGLE * i + rng.uniform(-0.65, 0.65)
        radius = spread * (1.13 - 0.66 * level) * rng.uniform(0.70, 1.48)
        lift = (0.155 + 0.10 * (i % 3)) * height * (1.12 - 0.72 * level)
        end = base + np.array([radius * np.cos(angle), radius * np.sin(angle), lift])
        thickness = girth * (0.75 - 0.50 * level) * rng.uniform(0.68, 1.16)
        pine_limb(meshes, base, end, angle, thickness, rng, shoots)
    return shoots


@cache
def limber_pine(variant, detailed):
    seed = 0x68AF + variant * 257
    mesh = MeshBuffers()
    shoots = pine_axes(mesh, variant, np.random.default_rng(seed))
    mesh.add(BARK, *shoot_wood(shoots))
    mesh.add(NEEDLES, *needle_sprays(shoots, seed))
    if detailed:
        mesh.add(
            NEEDLES,
            *needle_mesh(shoots, seed, pattern=FASCICLES, width=0.00072, length=0.051, stride=2),
        )
    result = {
        name: (np.asarray(v, dtype=np.float32), np.asarray(f, dtype=np.int32))
        for name, (v, f) in mesh.items()
    }
    radius = max(np.linalg.norm(v[:, :2], axis=1).max() for v, _ in result.values())
    return result, float(radius)
