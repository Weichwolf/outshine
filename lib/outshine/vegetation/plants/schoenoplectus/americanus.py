"""Three-sided junco culms with a compact lateral group of spikelets."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.emergent_mesh import attach_shoot
from outshine.vegetation.tube_topology import close_rings

TAXON_ID = "outshine:taxon:wcvp:262936"
GREEN = "chairmaker bulrush green culm"
STRAW = "chairmaker bulrush dry culm"
SPIKE = "chairmaker bulrush spikelets"
MATERIALS = {
    GREEN: PlantMaterial((0.148, 0.234, 0.069), 0.66, transmission=0.17),
    STRAW: PlantMaterial((0.396, 0.306, 0.151), 0.76, transmission=0.12),
    SPIKE: PlantMaterial((0.273, 0.139, 0.064), 0.82),
}
VARIANTS = 12


@cache
def tuft(variant, detailed):
    rng = np.random.default_rng(85933 + variant * 524)
    meshes = MeshBuffers()
    count = 10 if detailed else 8
    section = np.arange(3) * (-2 * np.pi / 3)
    stations = np.array((0.0, 0.37, 0.73, 0.90, 1.0))
    for index in range(count):
        angle = index * 2.39996
        radial = np.array([np.cos(angle), np.sin(angle), 0])
        root = radial * rng.uniform(0.0, 0.23)
        height = rng.uniform(0.45, 0.75) + 0.32 * variant / (VARIANTS - 1)
        lean = rng.uniform(0.09, 0.44)
        centres = root + stations[:, None] ** 2 * lean * radial
        centres[:, 2] = height * stations
        azimuth = section + angle
        vectors = np.column_stack((np.cos(azimuth), np.sin(azimuth), np.zeros(3)))
        radius = rng.uniform(0.0026, 0.0048) * np.array((1., 0.93, 0.73, 0.48, 0.045))
        rings = centres[:, None] + radius[:, None, None] * vectors
        material = STRAW if (index + variant) % 5 < 2 else GREEN
        stem = close_rings(
            rings, np.broadcast_to(vectors, rings.shape), centres,
            np.broadcast_to((0., 0., 1.), centres.shape),
        )
        meshes.add(material, stem["vertices"], stem["faces"])
        if (index + variant) % 3 == 0:
            anchor = centres[-2]
            for j in range(3 if detailed else 1):
                spike = axis_mesh(0.012 + 0.003 * j, 0.04, 0.0026, 0.0015, 2, 4)
                points = spike["vertices"][:, [0, 2, 1]] * [1, -1, 1]
                meshes.add(SPIKE, points + anchor + (0.004 + 0.004 * j) * radial, spike["faces"])
    mesh = {name: (np.asarray(v), np.asarray(f)) for name, (v, f) in meshes.items()}
    spread = max(np.linalg.norm(points[:, :2], axis=1).max() for points, _ in mesh.values())
    return mesh, spread


def shoot(above, below, root, bed, depth, size, direction, clearance, *, detailed):
    variant = min(int(size * VARIANTS), VARIANTS - 1)
    meshes, spread = tuft(variant, detailed)
    if clearance < spread:
        return
    attach_shoot(above, below, meshes, root, bed, depth, direction)
