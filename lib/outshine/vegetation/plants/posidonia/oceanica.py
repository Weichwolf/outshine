"""Posidonia oceanica with alternating strap leaves of several ages."""

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.curve_frame import arc_frame

TAXON_ID = "outshine:taxon:wcvp:308468"
MATERIAL = "posidonia"
OLD_LEAF = "posidonia old leaf"

MATERIALS = {
    MATERIAL: PlantMaterial((0.064, 0.139, 0.027), 0.62, transmission=0.3),
    OLD_LEAF: PlantMaterial((0.138, 0.168, 0.047), 0.73, transmission=0.23),
}


def strap(length, width, bend, roll, cup):
    radius = 0.5 * width
    cap = radius / length
    along = np.r_[np.linspace(0, 1 - 2 * cap, 7), 1 - cap, 1 - 0.35 * cap, 1]
    centre, _, lateral, normal = arc_frame(length, bend, roll, along)
    tip = np.minimum((1 - along) / cap, 1)
    half_width = radius * np.sqrt(tip * (2 - tip)) * np.minimum(1, 0.86 + 3 * along)
    edge = normal * (cup * half_width)[:, None]
    offset = lateral * half_width[:, None]
    points = np.stack((centre + edge - offset, centre, centre + edge + offset), axis=1)
    strips = np.arange(len(points) - 2)[:, None, None] * 3
    faces = strips + np.array([[0, 1, 3], [1, 4, 3], [1, 2, 4], [2, 5, 4]])
    cap_faces = 3 * (len(points) - 2) + np.array([[0, 1, 4], [1, 2, 4]])
    triangles = np.concatenate((faces.reshape(-1, 3), cap_faces))
    used, inverse = np.unique(triangles, return_inverse=True)
    return points.reshape(-1, 3)[used], inverse.reshape(-1, 3)


def shoot(rng):
    plant = MeshBuffers()
    count = rng.integers(6, 9)
    scale = rng.uniform(0.85, 1.16)
    for index in range(count):
        age = index / (count - 1)
        side = (-1) ** index
        azimuth = rng.uniform(-0.24, 0.24) + (np.pi if side < 0 else 0.0)
        inclination = 0.08 + 0.37 * age + rng.uniform(-0.035, 0.09)
        radial = np.array([np.cos(azimuth), np.sin(azimuth), 0.0])
        across = np.array([-radial[1], radial[0], 0.0])
        axis = radial * np.sin(inclination) + [0, 0, np.cos(inclination)]
        frame = np.column_stack((across, axis, np.cross(across, axis)))
        leaf, faces = strap(
            scale * (0.075 + 0.38 * age) * rng.uniform(0.82, 1.16),
            rng.uniform(0.0085, 0.0115),
            0.23 + age * rng.uniform(0.78, 1.47),
            rng.uniform(-0.34, 0.34),
            rng.uniform(0.10, 0.24),
        )
        material = OLD_LEAF if index >= count - 2 else MATERIAL
        plant.add(material, leaf @ frame.T + radial * 0.003, faces)
    return {name: (np.asarray(v), np.asarray(f)) for name, (v, f) in plant.items()}
