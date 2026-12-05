"""Two-ranked blades and separated flowering spikes of southern cattail."""

from dataclasses import replace
from functools import lru_cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.emergent_mesh import attach_shoot
from outshine.vegetation.graminoid import GRAMINOID_BLADE

TAXON_ID = "outshine:taxon:wcvp:270970"
LEAF = "southern cattail blades"
LITTER = "southern cattail standing litter"
CULM = "southern cattail culm"
FEMALE = "southern cattail female spike"
MALE = "southern cattail male spike"
MATERIALS = {
    LEAF: PlantMaterial((0.145, 0.272, 0.066), 0.64, transmission=0.29, smooth=True),
    LITTER: PlantMaterial((0.335, 0.263, 0.091), 0.79, transmission=0.13, smooth=True),
    CULM: PlantMaterial((0.157, 0.234, 0.071), 0.68, smooth=True),
    FEMALE: PlantMaterial((0.242, 0.112, 0.047), 0.86, smooth=True),
    MALE: PlantMaterial((0.339, 0.273, 0.119), 0.85, smooth=True),
}
VARIANTS = 12
CLUMP_SCALE = 0.84


@lru_cache(maxsize=VARIANTS * 4)
def tuft(variant, detailed):
    rng = np.random.default_rng(0x6A93 + variant * 371)
    meshes = MeshBuffers()
    height = 1.49 + 1.12 * variant / (VARIANTS - 1)
    blades = 7
    for index in range(blades):
        dead = index == 0 or (index == 1 and variant % 3 == 0)
        spread = 0.23 + 0.38 * (index / (blades - 1))
        blade = replace(
            GRAMINOID_BLADE, widest=0.18, base_fill=0.85, fold=0.16,
            length=height * rng.uniform(0.67, 1.05),
            width=rng.uniform(0.010, 0.017),
            bend=rng.uniform(0.49, 0.87) + 0.23 * dead,
            twist=rng.uniform(-0.25, 0.25),
        )
        mesh = blade.mesh(8 if detailed else 4, across=1)
        azimuth = (index % 2) * np.pi + rng.uniform(-0.38, 0.38)
        frame = Rotation.from_euler("ZX", (azimuth, np.pi / 2 - spread)).as_matrix()
        lateral = np.array([np.cos(azimuth), np.sin(azimuth), 0])
        vertices = mesh["vertices"] @ frame.T + lateral * (0.019 + 0.004 * index)
        meshes.add(LITTER if dead else LEAF, vertices, mesh["faces"])

    if variant % 3 == 0:
        stem_height = height * 0.85
        female_length = 0.14 + 0.08 * variant / (VARIANTS - 1)
        separation = 0.025
        for material, bottom, length, radius, tip in (
            (CULM, 0, stem_height + female_length + separation, 0.004, 0.0017),
            (FEMALE, stem_height, female_length, 0.010, 0.008),
            (MALE, stem_height + female_length + separation, 0.17, 0.004, 0.002),
        ):
            mesh = axis_mesh(length, 0.0, radius, tip, 4 if detailed else 2, 6 if detailed else 4)
            # axis_mesh uses Y as its growth axis.
            vertices = mesh["vertices"][:, [0, 2, 1]] * [1, -1, 1] + [0.025, 0.015, bottom]
            meshes.add(material, vertices, mesh["faces"])
    geometry = {
        name: (np.asarray(vertices), np.asarray(faces)) for name, (vertices, faces) in meshes.items()
    }
    spread = max(np.linalg.norm(points[:, :2], axis=1).max() for points, _ in geometry.values())
    return geometry, spread


def shoot(above, below, root, bed, depth, size, direction, clearance, *, detailed):
    variant = min(int(size * VARIANTS), VARIANTS - 1)
    meshes, spread = tuft(variant, detailed)
    if clearance < spread:
        return
    attach_shoot(above, below, meshes, root, bed, depth, direction)
