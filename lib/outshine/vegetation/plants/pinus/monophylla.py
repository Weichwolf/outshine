"""Low, irregular Mojave pinyon crowns built from curved limbs and short needles."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.needle_pattern import NeedlePattern
from outshine.vegetation.plant_levels import GOLDEN_ANGLE
from outshine.vegetation.woody_axis import woody_axis

from ._needles import needle_mesh, needle_sprays, shoot_wood

PINYON_TAXON = "outshine:taxon:wcvp:380231"
PINYON_PROFILE = "mojave-pinyon-1"
BARK = "pinyon bark"
FOLIAGE = "pinyon needles"
NEEDLE_PATTERN = NeedlePattern(
    spacing=0.0021,
    group_size=1,
    first=0.12,
    pitch=0.98,
    angle_variation=0.36,
    short_length=0.001,
    scale_variation=0.15,
)
NEEDLE_LENGTH_M = 0.030
NEEDLE_RADIUS_M = 0.00084

MATERIALS = {
    BARK: PlantMaterial((0.126, 0.101, 0.076), 0.93, detail="spruce bark"),
    FOLIAGE: PlantMaterial((0.098, 0.144, 0.06), 0.76, transmission=0.16),
}


def shoot_crown(curve, heading, extent, rng, shoots):
    for parameter in np.linspace(0.35, 1, 10):
        origin = curve(parameter)
        theta = heading + rng.uniform(-1.7, 1.7)
        reach = extent * rng.uniform(0.19, 0.32)
        out = np.array([np.cos(theta), np.sin(theta), rng.uniform(-0.28, 0.90)])
        for side in (-1, 1):
            shoots.append((origin, reach * out + [0, side * 0.057, side * 0.071]))


def limb(meshes, start, end, heading, base, rng, shoots):
    delta = end - start
    span = np.linalg.norm(delta[:2])
    controls = (
        start,
        start + 0.34 * delta - [0, 0, 0.13 * span],
        end - 0.22 * delta - [0, 0, 0.09 * span],
        end,
    )
    bough = woody_axis(
        meshes,
        controls,
        base,
        0.012,
        rng,
        stations=13,
        sides=9,
        wander=min(0.12, 0.065 * span),
        material=BARK,
    )
    for index, fraction in enumerate(np.linspace(0.30, 0.96, 7)):
        attachment = bough(fraction)
        angle = heading + (-1) ** index * rng.uniform(0.47, 1.48)
        extent = rng.uniform(0.49, 1.08) * (1.00 - 0.29 * fraction)
        shift = extent * np.array(
            [np.cos(angle), np.sin(angle), rng.uniform(0.32, 0.86)]
        )
        tip = attachment + shift
        controls = (attachment, attachment + 0.42 * shift - [0, 0, 0.11 * extent], tip)
        branch = woody_axis(
            meshes,
            controls,
            base * (0.33 - 0.13 * fraction),
            0.004,
            rng,
            stations=7,
            sides=6,
            wander=0.043 * extent,
            material=BARK,
        )
        shoot_crown(branch, angle, extent, rng, shoots)
    shoot_crown(bough, heading, 1.04, rng, shoots)


def pinyon_scaffold(meshes, variant, rng):
    height = (3.16, 4.07, 4.76, 5.39)[variant]
    width = (1.38, 1.84, 2.24, 2.41)[variant]
    girth = (0.127, 0.188, 0.228, 0.274)[variant]
    sway = rng.uniform(-0.5, 0.5, 2) * width
    end = np.r_[0.76 * sway, 0.94 * height]
    controls = ((0, 0, -0.31), (*(-0.38 * sway), 0.70), (*sway, height * 0.52), end)
    trunk = woody_axis(
        meshes,
        controls,
        girth,
        0.024,
        rng,
        stations=19,
        sides=14,
        trunk=True,
        wander=0.103,
        material=BARK,
    )
    shoots = []
    direction = rng.uniform(0, 2 * np.pi)
    for index, position in enumerate(np.linspace(0.34, 0.97, 8)):
        root = trunk(position)
        theta = direction + index * GOLDEN_ANGLE + rng.uniform(-0.44, 0.44)
        radius = width * (1.16 - 0.64 * position) * rng.uniform(0.72, 1.42)
        endpoint = root + radius * np.array([np.cos(theta), np.sin(theta), 0.0])
        endpoint[2] = height * rng.uniform(
            0.67 + 0.24 * position, 0.88 + 0.19 * position
        )
        limb(
            meshes,
            root,
            endpoint,
            theta,
            girth * (0.65 - 0.38 * position) * rng.uniform(0.8, 1.13),
            rng,
            shoots,
        )
    return shoots


@cache
def pinyon(variant, detailed):
    seed = 0xE851 + variant * 193
    scaffold = MeshBuffers()
    shoots = pinyon_scaffold(scaffold, variant, np.random.default_rng(seed))
    scaffold.add(BARK, *shoot_wood(shoots))
    points, faces = needle_sprays(shoots, seed)
    if detailed:
        organs, triangles = needle_mesh(
            shoots,
            seed,
            pattern=NEEDLE_PATTERN,
            width=NEEDLE_RADIUS_M,
            length=NEEDLE_LENGTH_M,
        )
        faces = np.concatenate((faces, triangles + len(points)))
        points = np.concatenate((points, organs))
    meshes = dict(scaffold) | {FOLIAGE: (points, faces)}
    data = {
        name: (
            np.asarray(vertices, dtype=np.float32),
            np.asarray(faces, dtype=np.int32),
        )
        for name, (vertices, faces) in meshes.items()
    }
    radius = max(np.linalg.norm(v[:, :2], axis=1).max() for v, _ in data.values())
    return data, float(radius)
