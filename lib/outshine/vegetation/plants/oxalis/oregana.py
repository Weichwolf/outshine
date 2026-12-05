"""Basal trifoliate leaves of redwood sorrel."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.plants.oxalis._leaflet import leaflet

TAXON_ID = "outshine:taxon:wcvp:2393990"
PROFILE = "redwood sorrel"
LEAF = "redwood sorrel leaf"
SHADE_LEAF = "redwood sorrel shade leaf"
PETIOLE = "redwood sorrel petiole"
MATERIALS = {
    LEAF: PlantMaterial(
        (0.073, 0.195, 0.035), 0.57, transmission=0.32, backface=(0.143, 0.116, 0.064)
    ),
    SHADE_LEAF: PlantMaterial(
        (0.049, 0.141, 0.037), 0.61, transmission=0.27, backface=(0.115, 0.086, 0.058)
    ),
    PETIOLE: PlantMaterial((0.107, 0.082, 0.046), 0.73),
}

@cache
def geometry(variant, detailed):
    rng = np.random.default_rng(0xA5BB + variant)
    mesh = MeshBuffers()
    blade, faces = leaflet(detailed)
    leaf_material = LEAF if variant % 2 == 0 else SHADE_LEAF
    for i in range(4 + variant):
        length = rng.uniform(0.061, 0.136)
        heading = 2.39996 * i + rng.uniform(-0.39, 0.39)
        incline = rng.uniform(0.94, 1.38)
        turn = Rotation.from_euler("ZX", (heading, incline))
        hub = turn.apply([0.0, length, 0.0])
        size = rng.uniform(0.017, 0.031)
        phase = heading + rng.uniform(-0.77, 0.77)
        pitch = rng.uniform(-0.14, 0.16)
        if detailed:
            stem = axis_mesh(length, 0, 0.00102, 0.00057, 2, 4)
            mesh.add(PETIOLE, turn.apply(stem["vertices"]), stem["faces"])
        for lobe, angle in enumerate((0, 2.0943951, -2.0943951)):
            leaf_size = size * (1.0 if lobe == 0 else 0.92)
            surface = Rotation.from_euler("ZX", (phase + angle, pitch))
            mesh.add(leaf_material, surface.apply(blade * leaf_size) + hub, faces)
    parts = {
        material: (
            np.asarray(points, dtype=np.float32),
            np.asarray(triangles, dtype=np.int32),
        )
        for material, (points, triangles) in mesh.items()
    }
    radius = max(
        np.linalg.norm(points[:, :2], axis=1).max() for points, _ in parts.values()
    )
    return parts, float(radius)
