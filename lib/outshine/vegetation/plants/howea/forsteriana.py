"""The slender ringed stipe and spreading crown of Howea forsteriana."""

from functools import cache, lru_cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.plants._pinnate_palm import (
    STIPE_BURIAL_M,
    pinnate_frond,
    stipe_mesh,
)

TAXON_ID = "outshine:taxon:wcvp:100448"
PROFILE = "kentia-palm-1"
STIPE = "kentia palm bark"
SCARS = "kentia palm leaf scars"
RACHIS = "kentia palm rachis"
PINNAE = "kentia palm pinnae"
VARIANTS = 4

MATERIALS = {
    STIPE: PlantMaterial((0.218, 0.216, 0.175), 0.82),
    SCARS: PlantMaterial((0.276, 0.273, 0.221), 0.79),
    RACHIS: PlantMaterial((0.241, 0.295, 0.119), 0.69),
    PINNAE: PlantMaterial(
        (0.108, 0.231, 0.054), 0.53,
        transmission=0.2,
        backface=(0.163, 0.277, 0.093),
    ),
}


@cache
def kentia_crown(variant, detailed):
    rng = np.random.default_rng([0xF057, variant])
    count = (12, 14, 15, 13)[variant]
    age = np.linspace(0, 1, count)
    headings = np.arange(count) * 2.39996 + rng.uniform(-0.28, 0.28, count)
    tilts = 1.08 - 1.03 * age + rng.uniform(-0.09, 0.12, count)
    lengths = (0.54 + 0.46 * np.sin(2.25 * age)) * rng.uniform(3.05, 3.88, count)
    bends = -rng.uniform(0.61, 1.09, count) - 0.29 * age
    petioles = rng.uniform(0.59, 0.88, count)
    pairs = rng.integers(36, 53, count)
    reaches = rng.uniform(0.73, 0.96, count)
    meshes = MeshBuffers()
    for index, heading in enumerate(headings):
        pinnate_frond(
            meshes,
            (0, 0, -0.60 * age[index]),
            Rotation.from_euler("ZX", (heading, tilts[index])),
            rng,
            length=lengths[index],
            bend=bends[index],
            petiole=petioles[index],
            pinnae=int(pairs[index]),
            width=0.079,
            reach=reaches[index],
            droop=0.87,
            detailed=detailed,
            rachis=RACHIS,
            foliage=PINNAE,
            basal_radius=0.021,
        )
    return {
        name: (np.asarray(vertices, dtype="f4"), np.asarray(faces, dtype="i4"))
        for name, (vertices, faces) in meshes.items()
    }


@lru_cache(maxsize=128)
def kentia_palm(variant, detailed, height_m, canopy_ns_m, dbh_m, angle):
    """Fit a crown to the inventory's total height and north–south spread."""
    high, _ = kentia_crown(variant, True)[PINNAE]
    north = high[:, :2] @ (np.sin(angle), np.cos(angle))
    crown_top = float(high[:, 2].max())
    width_scale = canopy_ns_m / np.ptp(north)
    height_scale = min(width_scale, 0.37 * height_m / crown_top)
    stipe_height = height_m - crown_top * height_scale + STIPE_BURIAL_M
    radius = dbh_m * 0.5
    rng = np.random.default_rng([0xE17A, variant])
    lean = rng.uniform(-0.037, 0.037, 2) * stipe_height
    wave = rng.uniform(-0.018, 0.018, 2) * stipe_height
    meshes = MeshBuffers()
    crown_root = stipe_mesh(
        meshes,
        stipe_height,
        radius,
        lean,
        wave,
        detailed,
        rng,
        bark=STIPE,
        leaf_scars=SCARS,
        spacing=(0.072, 0.19),
        top_taper=0.17,
        shoulder_width=0.047,
        measured_dbh=True,
    )
    products = {
        name: (np.asarray(vertices, dtype="f4"), np.asarray(faces, dtype="i4"))
        for name, (vertices, faces) in meshes.items()
    }
    scale = (width_scale, width_scale, height_scale)
    for name, (vertices, faces) in kentia_crown(variant, detailed).items():
        products[name] = ((vertices * scale + crown_root).astype("f4"), faces)
    return products
