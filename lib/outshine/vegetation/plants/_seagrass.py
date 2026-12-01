"""Shared ribbon leaves for marine flowering plants."""

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.vegetation import Blade


def seagrass_shoot(form, rng, *, length, width, segments):
    plant = MeshBuffers()
    phase = rng.uniform(0, 2 * np.pi)
    for index in range(rng.integers(3, 6)):
        azimuth = phase + 2.4 * index + rng.uniform(-0.35, 0.35)
        c, s = np.cos(azimuth), np.sin(azimuth)
        radial = np.array([c, s, 0])
        across = np.array([-s, c, 0])
        inclination = rng.uniform(0.12, 0.50)
        axis = np.sin(inclination) * radial + [0, 0, np.cos(inclination)]
        frame = np.column_stack((across, axis, np.cross(across, axis)))
        leaf = Blade(
            length=length * rng.uniform(0.46, 1.21),
            width=width * rng.uniform(0.67, 1.15),
            widest=0.27,
            base_fill=0.61,
            lobes=0,
            bend=rng.uniform(0.52, 1.14),
            fold=0.17,
            twist=rng.uniform(-0.34, 0.34),
            petiole=0,
        ).mesh(segments)
        plant.add(form, leaf["vertices"] @ frame.T + radial * 0.003, leaf["faces"])
    vertices, faces = plant[form]
    return {form: (np.asarray(vertices), np.asarray(faces))}
