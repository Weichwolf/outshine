"""Silvery dune grass with creeping culms and radial female heads."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.graminoid import graminoid_tuft_mesh

TAXON_ID = "outshine:taxon:wcvp:443917"
LEAVES = "spinifex leaves"
STOLONS = "spinifex stolons"
HEADS = "spinifex seed heads"
FRUIT_MONTHS = frozenset((11, 12, 1, 2, 3, 4, 5))

MATERIALS = {
    LEAVES: PlantMaterial((0.32, 0.355, 0.239), 0.86, transmission=0.29),
    STOLONS: PlantMaterial((0.214, 0.152, 0.081), 0.92),
    HEADS: PlantMaterial((0.42, 0.348, 0.194), 0.89),
}


def female_head(meshes, rng, origin, detailed):
    culm = axis_mesh(0.28, 0.15, 0.0021, 0.0015, 4, 5)
    upright = Rotation.from_euler("X", np.pi / 2)
    centre = upright.apply(arc_frame(0.28, 0.15, 0, 1)[0]) + origin
    meshes.add(STOLONS, upright.apply(culm["vertices"]) + origin, culm["faces"])
    for index, z in enumerate(np.linspace(-0.74, 0.96, 28 if detailed else 14)):
        angle = 2.39996 * index + rng.uniform(-0.13, 0.13)
        lean = Rotation.from_euler("ZX", (angle, np.arcsin(z)))
        awn = axis_mesh(rng.uniform(0.074, 0.124), -0.14, 0.0012, 0.00035, 3, 3)
        meshes.add(HEADS, lean.apply(awn["vertices"]) + centre, awn["faces"])


@cache
def spinifex(variant, detailed, *, fruit=False):
    rng = np.random.default_rng(0x56A9 + variant)
    meshes = MeshBuffers()
    for runner in range(3):
        direction = 2.4 * runner + rng.uniform(-0.31, 0.31)
        rotation = Rotation.from_euler("Z", direction)
        span = rng.uniform(0.17, 0.27)
        stolon = axis_mesh(span, 0.10, 0.0026, 0.0018, 4, 5)
        meshes.add(STOLONS, rotation.apply(stolon["vertices"]), stolon["faces"])
        for fraction in (0.28, 0.94):
            origin = rotation.apply((0, fraction * span, 0.012))
            tuft = graminoid_tuft_mesh(
                int(rng.integers(2**32)),
                blades=16,
                segments=7 if detailed else 3,
                length_m=(0.15, 0.32),
                width_m=(0.0024, 0.0044),
                lean_rad=(0.29, 1.05),
                bend_rad=(0.35, 1.22),
            )
            meshes.add(LEAVES, tuft["vertices"] + origin, tuft["faces"])
    if fruit and variant % 2 == 0:
        female_head(meshes, rng, np.array((0.035, 0.055, 0.005)), detailed)
    radius = np.linalg.norm(np.asarray(meshes[LEAVES][0])[:, :2], axis=1).max()
    return meshes, float(radius)
