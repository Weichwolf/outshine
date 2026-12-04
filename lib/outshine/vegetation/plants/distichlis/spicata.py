"""Rhizomatous saltgrass with stiff, two-ranked leaves on its shoots."""

from dataclasses import replace
from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.emergent_mesh import attach_shoot
from outshine.vegetation.graminoid import GRAMINOID_BLADE

TAXON_ID = "outshine:taxon:wcvp:409971"
GREEN = "saltgrass living leaves"
STRAW = "saltgrass standing litter"
MATERIALS = {
    GREEN: PlantMaterial((0.20, 0.285, 0.092), 0.69, transmission=0.24, smooth=True),
    STRAW: PlantMaterial((0.354, 0.289, 0.136), 0.76, transmission=0.11, smooth=True),
}
VARIANTS = 12


@cache
def cushion(variant, detailed):
    rng = np.random.default_rng(44693 + variant * 8677)
    meshes = MeshBuffers()
    shoots = 11 if detailed else 8
    radius = 0.12 + 0.15 * variant / (VARIANTS - 1)
    for index in range(shoots):
        azimuth = index * 2.39996 + rng.uniform(-0.25, 0.25)
        radial = np.array([np.cos(azimuth), np.sin(azimuth), 0.0])
        root = radial * radius * np.sqrt((index + 0.5) / shoots)
        height = rng.uniform(0.14, 0.25) + 0.11 * variant / (VARIANTS - 1)
        lean = rng.uniform(0.07, 0.75)
        material = STRAW if (index + variant) % 5 == 0 else GREEN
        stem = axis_mesh(height, 0., 0.0016, 0.0008, 2, 3)
        frame = Rotation.from_euler("ZX", (azimuth, np.pi / 2 - lean)).as_matrix()
        meshes.add(material, stem["vertices"] @ frame.T + root, stem["faces"])
        leaves = 6 if detailed else 4
        for leaf, station in enumerate(np.linspace(0.10, 0.97, leaves)):
            blade = replace(
                GRAMINOID_BLADE, length=rng.uniform(0.058, 0.14) * (1.09 - 0.39 * station),
                width=rng.uniform(0.0017, 0.0039), bend=rng.uniform(0.05, 0.35),
                fold=0.30,
            )
            mesh = blade.mesh(3 if detailed else 2, across=1)
            angle = azimuth + (leaf % 2) * np.pi
            orientation = Rotation.from_euler("ZX", (angle, rng.uniform(0.45, 0.95)))
            anchor = root + frame[:, 1] * (station * height)
            meshes.add(material, orientation.apply(mesh["vertices"]) + anchor, mesh["faces"])
    return {name: (np.asarray(v), np.asarray(f)) for name, (v, f) in meshes.items()}


def shoot(above, below, root, bed, depth, size, direction, clearance, *, detailed):
    variant = min(int(size * VARIANTS), VARIANTS - 1)
    if clearance < 0.34:
        return
    attach_shoot(above, below, cushion(variant, detailed), root, bed, depth, direction)
