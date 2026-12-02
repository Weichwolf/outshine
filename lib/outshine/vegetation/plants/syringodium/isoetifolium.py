"""Syringodium isoetifolium with narrow cylindrical leaves on an erect shoot."""

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh, profiled_axis_mesh
from outshine.vegetation.profiles import Profile
from outshine.vegetation.shoot_plan import normal_frame

TAXON_ID = "outshine:taxon:wcvp:288222"
MATERIAL = "noodle seagrass"
BLADE_RADIUS = Profile(np.array([0.68, 0.97, 1.0, 0.98, 0.92, 0.75, 0.12]))

MATERIALS = {
    MATERIAL: PlantMaterial((0.107, 0.181, 0.052), 0.65, transmission=0.26),
}


def shoot(rng, *, detailed=True):
    plant = MeshBuffers()
    azimuth = rng.uniform(0, 2 * np.pi)
    count = rng.integers(2, 4)
    heights = np.arange(count) * rng.uniform(0.011, 0.017)
    stem = axis_mesh(heights[-1] + 0.004, 0, 0.00165, 0.0011, 2, 5)
    plant.add(MATERIAL, stem["vertices"][:, [0, 2, 1]] * [1, -1, 1], stem["faces"])
    for index, height in enumerate(heights):
        angle = azimuth + 2.39 * index + rng.uniform(-0.32, 0.32)
        radial = np.array([np.cos(angle), np.sin(angle), 0.0])
        tilt = rng.uniform(0.13, 0.36)
        direction = radial * np.sin(tilt) + [0, 0, np.cos(tilt)]
        frame = normal_frame(direction, [0, 0, -1])
        length = rng.uniform(0.079, 0.158)
        radius = rng.uniform(0.00058, 0.00094)
        segments, sides = (6, 5) if detailed else (3, 3)
        leaf = profiled_axis_mesh(
            length, rng.uniform(0.16, 0.63), radius, BLADE_RADIUS, segments, sides,
        )
        origin = 0.0008 * radial + [0, 0, height]
        plant.add(MATERIAL, leaf["vertices"] @ frame.T + origin, leaf["faces"])
    vertices, faces = plant[MATERIAL]
    return {MATERIAL: (np.asarray(vertices), np.asarray(faces))}
