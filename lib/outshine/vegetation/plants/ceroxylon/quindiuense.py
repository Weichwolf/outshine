"""The white stipe and pendulous crown of Ceroxylon quindiuense."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._pinnate_palm import pinnate_frond, stipe_mesh

TAXON_ID = "outshine:taxon:wcvp:37270"
PROFILE = "quindio-wax-palm-1"
STIPE = "wax palm stipe"
SCARS = "wax palm leaf scars"
RACHIS = "wax palm rachis"
PINNAE = "wax palm pinnae"
HEIGHTS = (21.4, 29.5, 37.6, 44.4)
RADII_M = (0.137, 0.170, 0.177, 0.186)

MATERIALS = {
    STIPE: PlantMaterial((0.515, 0.499, 0.456), 0.75),
    SCARS: PlantMaterial((0.285, 0.271, 0.238), 0.81),
    RACHIS: PlantMaterial((0.268, 0.276, 0.149), 0.73),
    PINNAE: PlantMaterial(
        (0.137, 0.203, 0.064), 0.61,
        transmission=0.22,
        backface=(0.305, 0.347, 0.21),
    ),
}


@cache
def wax_palm(variant, detailed):
    height, radius = HEIGHTS[variant], RADII_M[variant]
    rng = np.random.default_rng([0xCE20, variant])
    lean = rng.uniform(-0.035, 0.035, 2) * height
    wave = rng.uniform(-0.012, 0.012, 2) * height
    count = (15, 17, 19, 17)[variant]
    ages = np.linspace(0, 1, count)
    headings = np.arange(count) * 2.39996 + rng.uniform(-0.24, 0.24, count)
    tilts = 1.05 * (1 - ages**0.67) + rng.uniform(-0.11, 0.17, count)
    length = (0.63 + 0.37 * np.sin(2.2 * ages)) * rng.uniform(3.6, 5.15, count)
    bend = -rng.uniform(0.84, 1.66, count)
    petiole = rng.uniform(0.48, 0.79, count)
    pinnae = rng.integers(84, 115, count)
    reaches = rng.uniform(0.89, 1.45, count)
    meshes = MeshBuffers()
    stem = stipe_mesh(
        meshes,
        height,
        radius,
        lean,
        wave,
        detailed,
        np.random.default_rng([0x142B, variant]),
        bark=STIPE,
        leaf_scars=SCARS,
    )
    for index, heading in enumerate(headings):
        rotation = Rotation.from_euler("ZX", (heading, tilts[index]))
        origin = stem + (
            radius * -np.sin(heading),
            radius * np.cos(heading),
            -0.47 * ages[index],
        )
        pinnate_frond(
            meshes,
            origin,
            rotation,
            rng,
            length=length[index],
            bend=bend[index],
            petiole=petiole[index],
            pinnae=int(pinnae[index]),
            width=0.047,
            reach=reaches[index],
            droop=1.27,
            detailed=detailed,
            rachis=RACHIS,
            foliage=PINNAE,
        )
    products = {
        material: (np.asarray(vertices, dtype="f4"), np.asarray(faces, dtype="i4"))
        for material, (vertices, faces) in meshes.items()
    }
    reach = max(
        np.linalg.norm(vertices[:, :2], axis=1).max()
        for vertices, _ in products.values()
    )
    return products, reach
