"""Slender Yucca elata crowns and persistent inflorescences."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.woody_axis import woody_axis

from ._rosettes import DEAD_LEAVES, GOLDEN_ANGLE, leaf_ribbons, unit, yucca_meshes

TAXON_ID = "outshine:taxon:wcvp:291773"

SOAP_BARK = "soaptree yucca bark"


SOAP_LEAVES = "soaptree yucca leaves"


SOAP_STALK = "soaptree yucca stalk"


def _bake_bark(noise, fine, grain, patches):
    fibres = noise((15, 2.5))
    scars = np.maximum(noise((2.7, 8.4)) + 0.18 * fibres - 0.58, 0)
    tint = 0.97 + 0.082 * fibres - 0.21 * scars + 0.078 * patches
    roughness = 0.88 + 0.031 * scars + 0.017 * grain
    height = 0.0009 * fibres - 0.0024 * scars + 0.00036 * fine
    macro = 0.5 + 0.15 * patches
    return tint, roughness, height, macro


MATERIALS = {
    SOAP_BARK: PlantMaterial(
        (0.139, 0.108, 0.073), 0.89,
        detail=SOAP_BARK,
        detail_scale=(1.87, 8.6, 0.013),
        bake_detail=_bake_bark,
    ),
    SOAP_LEAVES: PlantMaterial((0.191, 0.256, 0.094), 0.76, transmission=0.19),
    SOAP_STALK: PlantMaterial((0.164, 0.11, 0.052), 0.89),
}


def spent_panicle(meshes, start, axis, rng, detailed):
    rise = rng.uniform(0.68, 1.24)
    stalk = woody_axis(
        meshes,
        (start, start + axis * rise * 0.38, start + axis * rise),
        0.014,
        0.003,
        rng,
        stations=9,
        sides=6,
        wander=0.012,
        material=SOAP_STALK,
    )
    rotation = rng.uniform(0, 2 * np.pi)
    for row, progress in enumerate(np.linspace(0.52, 0.95, 9 if detailed else 6)):
        angle = rotation + row * GOLDEN_ANGLE
        radial = np.array((np.cos(angle), np.sin(angle), 0.0))
        base = stalk(progress)
        tip = base + (0.15 * (1 - progress) + 0.024) * radial + 0.052 * axis
        woody_axis(
            meshes,
            (base, (base + tip) * 0.5, tip),
            0.0037,
            0.0018,
            rng,
            stations=3,
            sides=5,
            wander=0.003,
            material=SOAP_STALK,
        )
        woody_axis(
            meshes,
            (tip - 0.014 * axis, tip, tip + 0.032 * axis),
            0.009,
            0.004,
            rng,
            stations=4,
            sides=5,
            wander=0.002,
            material=SOAP_STALK,
        )


@cache
def soaptree_yucca(variant, detailed):
    rng = np.random.default_rng(76151 + 223 * variant)
    height = (0.24, 0.84, 1.37, 1.89)[variant] * rng.uniform(0.94, 1.08)
    lean = rng.uniform(-0.23, 0.23, 2) * height
    end = np.r_[lean, height]
    meshes = MeshBuffers()
    trunk = woody_axis(
        meshes,
        ((0, 0, -0.35), (*(-0.19 * lean), 0.26 * height), end),
        (0.057, 0.077, 0.095, 0.110)[variant],
        0.046,
        rng,
        stations=14,
        sides=9,
        trunk=variant > 0,
        wander=min(0.018, 0.018 * height),
        material=SOAP_BARK,
    )
    crowns = [(end, unit(trunk.derivative()(1)))]
    if variant == 3:
        base = trunk(0.62)
        direction = unit(np.r_[lean, 0.25])
        twig = base + 0.53 * direction + np.array((0, 0, 0.29))
        fork = woody_axis(
            meshes,
            (base, (base + twig) * 0.5, twig),
            0.048,
            0.033,
            rng,
            stations=8,
            sides=8,
            wander=0.024,
            material=SOAP_BARK,
        )
        crowns.append((twig, unit(fork.derivative()(1))))
    for index, (anchor, axis) in enumerate(crowns):
        leaves = np.random.default_rng(rng.integers(2**32))
        for dry in (False, True):
            if dry and variant == 0:
                continue
            leaf_ribbons(
                meshes,
                anchor,
                axis,
                DEAD_LEAVES if dry else SOAP_LEAVES,
                leaves,
                joshua=False,
                dry=dry,
                detailed=detailed,
                soaptree=True,
            )
        if index == 0 and variant in (1, 3):
            flowers = np.random.default_rng(rng.integers(2**32))
            spent_panicle(meshes, anchor + 0.13 * axis, axis, flowers, detailed)
    return yucca_meshes(meshes)
