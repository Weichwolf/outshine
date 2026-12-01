"""Tree-like branching of western Yucca brevifolia."""

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.woody_axis import woody_axis

from ._rosettes import GOLDEN_ANGLE, JOSHUA_BARK, rosette, unit

JOSHUA_TAXON = "outshine:taxon:wcvp:291788"


JOSHUA_PROFILE = "western-joshua-tree-1"

MATERIALS = {
    "joshua tree bark": PlantMaterial(
        (0.144, 0.116, 0.086), 0.92,
        detail="umbrella thorn bark",
    ),
    "joshua tree leaves": PlantMaterial((0.18, 0.219, 0.087), 0.75, transmission=0.16),
}


def grow_branch(meshes, start, heading, reach, rise, girth, forks, rng, detailed):
    step = reach * np.array([np.cos(heading), np.sin(heading), 0.0])
    up = np.array([0.0, 0.0, rise])
    end = start + step + up
    controls = (start, start + 0.29 * step + 0.40 * up, end - 0.27 * up, end)
    branch = woody_axis(
        meshes,
        controls,
        girth,
        girth * (0.56 if forks else 0.36),
        rng,
        stations=11,
        sides=9,
        wander=min(0.12, 0.07 * rise),
        material=JOSHUA_BARK,
    )
    if not forks:
        rosette(meshes, end, unit(branch.derivative()(1)), rng, True, detailed)
        return
    joint = branch(rng.uniform(0.74, 0.91))
    lean = rng.uniform(0.59, 1.22)
    for side in (-1, 1):
        grow_branch(
            meshes,
            joint,
            heading + side * (lean + rng.uniform(-0.26, 0.27)),
            reach * rng.uniform(0.42, 0.78),
            rise * rng.uniform(0.49, 0.82),
            0.60 * girth,
            forks - 1,
            rng,
            detailed,
        )


def joshua_tree(meshes, rng, variant, mature, detailed):
    sway = rng.uniform(0.14, 0.42, 2) * rng.choice((-1, 1), 2)
    height = rng.uniform(1.85, 2.55) if mature else rng.uniform(1.05, 2.22)
    end = np.r_[sway, height]
    girth = rng.uniform(0.18, 0.28) if mature else rng.uniform(0.092, 0.144)
    controls = ((0, 0, -0.31), (*(-0.48 * sway), 0.47), (0, 0, 0.75 * height), end)
    trunk = woody_axis(
        meshes,
        controls,
        girth,
        0.63 * girth,
        rng,
        stations=16,
        sides=12,
        trunk=True,
        wander=0.077,
        material=JOSHUA_BARK,
    )
    if not mature:
        rosette(meshes, end, unit(trunk.derivative()(1)), rng, True, detailed)
        return
    rotation = rng.uniform(0, 2 * np.pi)
    for branch in range(3 + variant % 2):
        heading = rotation + branch * GOLDEN_ANGLE + rng.uniform(-0.43, 0.43)
        body = trunk(1 - rng.uniform(0.06, 0.33) * (branch > 0))
        grow_branch(
            meshes,
            body,
            heading,
            rng.uniform(0.52, 1.14),
            rng.uniform(0.61, 1.34),
            girth * rng.uniform(0.38, 0.52),
            1 + (branch == 0 and variant != 0),
            rng,
            detailed,
        )
