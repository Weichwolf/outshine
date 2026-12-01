"""Ring-scarred coconut stipes with long, arched pinnate crowns."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._pinnate_palm import pinnate_frond, stipe_mesh

TAXON_ID = "outshine:taxon:wcvp:44645"
PROFILE = "coconut-palm-1"
STIPE = "coconut bark"
SCARS = "coconut leaf scars"
RACHIS = "coconut rachis"
PINNAE = "coconut pinnae"
DRY_PINNAE = "coconut dead pinnae"

MATERIALS = {
    STIPE: PlantMaterial((0.257, 0.231, 0.174), 0.81),
    SCARS: PlantMaterial((0.16, 0.134, 0.092), 0.86),
    RACHIS: PlantMaterial((0.253, 0.311, 0.106), 0.61),
    PINNAE: PlantMaterial(
        (0.134, 0.22, 0.041), 0.51,
        transmission=0.19,
        backface=(0.21, 0.28, 0.069),
    ),
    DRY_PINNAE: PlantMaterial((0.29, 0.209, 0.066), 0.74),
}


def crown(meshes, root, count, variant, detailed, rng):
    age = np.linspace(0, 1, count)
    azimuth = np.arange(count) * 2.39996 + rng.uniform(-0.28, 0.28, count)
    tilt = 1.26 - 1.37 * age + rng.uniform(-0.16, 0.16, count)
    length = rng.uniform(4.10, 5.25, count) * (0.60 + 0.40 * np.sin(age * 2.62))
    length *= (0.94, 1.00, 1.08, 0.92)[variant]
    bend = -rng.uniform(0.76, 1.25, count) - 0.30 * age
    petiole = rng.uniform(0.77, 1.08, count)
    pairs = rng.integers(78, 113, count)
    for i, heading in enumerate(azimuth):
        dead = i >= count - (1 + variant % 3)
        pinnate_frond(
            meshes,
            root - [0.0, 0.0, 0.76 * age[i]],
            Rotation.from_euler("ZX", (heading, tilt[i] - 0.28 * dead)),
            rng,
            length=length[i],
            bend=bend[i],
            petiole=petiole[i],
            pinnae=int(pairs[i]),
            width=0.043,
            reach=rng.uniform(0.88, 1.22),
            droop=rng.uniform(0.69, 0.94),
            detailed=detailed,
            rachis=RACHIS,
            foliage=DRY_PINNAE if dead else PINNAE,
            basal_radius=0.044,
        )


@cache
def coconut_palm(variant, detailed):
    rng = np.random.default_rng([0xC0C05, variant])
    height, radius = ((6.4, 0.17), (9.1, 0.19), (12.3, 0.205), (7.3, 0.18))[variant]
    lean = height * np.array([(0.30, 0.17, 0.22, 0.37)[variant], 0.03])
    sweep = height * rng.uniform(-0.027, 0.027, 2)
    meshes = MeshBuffers()
    root = stipe_mesh(
        meshes,
        height,
        radius,
        lean,
        sweep,
        detailed,
        rng,
        bark=STIPE,
        leaf_scars=SCARS,
        spacing=(0.106, 0.23),
        top_taper=0.18,
        shoulder_width=0.018,
    )
    crown(meshes, root, (19, 23, 24, 20)[variant], variant, detailed, rng)
    products = {
        name: (np.asarray(points, dtype="f4"), np.asarray(faces, dtype="i4"))
        for name, (points, faces) in meshes.items()
    }
    # A crown can overhang a route when the trunk and hanging fronds
    # keep the pedestrian clearance. Include the smallest placement scale.
    reach = max(
        np.linalg.norm(points[points[:, 2] < 3.25, :2], axis=1).max(initial=0)
        for points, _ in products.values()
    )
    return products, reach
