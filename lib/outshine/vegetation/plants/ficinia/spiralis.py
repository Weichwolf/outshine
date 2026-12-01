"""Gold and yellow-green pīngao shoots from close-spaced rhizome offsets."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.graminoid import graminoid_tuft_mesh

TAXON_ID = "outshine:taxon:wcvp:463172"
FRESH = "pingao leaves"
DRY = "pingao golden leaves"

MATERIALS = {
    FRESH: PlantMaterial((0.315, 0.312, 0.079), 0.84, transmission=0.29),
    DRY: PlantMaterial((0.529, 0.268, 0.052), 0.88, transmission=0.19),
}


@cache
def pingao(variant, detailed):
    rng = np.random.default_rng(0xAED9 + variant)
    meshes = MeshBuffers()
    for index in range(3):
        angle = 2.4 * index + rng.uniform(-0.25, 0.25)
        distance = rng.uniform(0.065, 0.14)
        origin = distance * np.array((np.cos(angle), np.sin(angle), 0.0))
        tuft = graminoid_tuft_mesh(
            int(rng.integers(2**32)),
            blades=19,
            segments=8 if detailed else 4,
            length_m=(0.25, 0.66),
            width_m=(0.0023, 0.005),
            lean_rad=(0.06, 0.93),
            bend_rad=(0.10, 0.61),
        )
        gold = rng.random(19) < 0.34 + 0.12 * variant
        dry = gold[tuft["blade_index"][tuft["faces"][:, 0]]]
        for name, selected in ((FRESH, ~dry), (DRY, dry)):
            if selected.any():
                used, indices = np.unique(tuft["faces"][selected], return_inverse=True)
                meshes.add(
                    name, tuft["vertices"][used] + origin, indices.reshape(-1, 3)
                )
    radius = max(
        np.linalg.norm(np.asarray(xyz)[:, :2], axis=1).max()
        for xyz, _ in meshes.values()
    )
    return meshes, float(radius)
