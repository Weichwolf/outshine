"""Vegetative wood sorrel with basal petioles and three obcordate leaflets."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.plants.oxalis._leaflet import leaflet

TAXON_ID = "outshine:taxon:wcvp:2394737"
LEAF = "wood sorrel leaf"
PETIOLE = "wood sorrel petiole"
MATERIALS = {
    LEAF: PlantMaterial(
        (0.091, 0.205, 0.046), 0.59, transmission=0.32, backface=(0.121, 0.172, 0.069), detail="leaf",
    ),
    PETIOLE: PlantMaterial((0.118, 0.120, 0.051), 0.72),
}

PETIOLE_LENGTH_M = (0.037, 0.107)
STEM_SIDES = 3
LEAFLET_LENGTH_M = (0.013, 0.020)
LEAF_FOLD = {"root": 1, "tip": 5, "length": 1.4, "shoulder": .60, "bend": 1.}
PROBE_OUTLINE = (1, 2, 3, 4, 5, 6, 7, 8)


@cache
def geometry():
    mesh = MeshBuffers()
    random = np.random.default_rng(0x2394)
    points, faces = leaflet(False)
    for i in range(7):
        angle = 2.39996 * i
        root = random.uniform(0.039, 0.105) * np.array([np.cos(angle), np.sin(angle), 0.0])
        for petiole in range(5):
            length = random.uniform(*PETIOLE_LENGTH_M)
            heading = angle + 2.39996 * petiole + random.uniform(-0.28, 0.28)
            tilt = random.uniform(0.94, 1.48)
            turn = Rotation.from_euler("ZX", (heading, tilt))
            hub = root + turn.apply([0, length, 0])
            stem = axis_mesh(length, 0.0, 0.00065, 0.00035, 2, STEM_SIDES)
            mesh.add(PETIOLE, turn.apply(stem["vertices"]) + root, stem["faces"])
            size = random.uniform(*LEAFLET_LENGTH_M)
            pitch = random.uniform(-0.26, 0.18)
            for lobe, spread in enumerate((0.0, 2 * np.pi / 3, -2 * np.pi / 3)):
                rotation = Rotation.from_euler("ZX", (heading + spread, pitch))
                dimensions = size * (1.0 if lobe == 0 else 0.90)
                mesh.add(LEAF, rotation.apply(points * dimensions) + hub, faces)
    return {key: (np.asarray(v), np.asarray(f, dtype=np.int32)) for key, (v, f) in mesh.items()}
