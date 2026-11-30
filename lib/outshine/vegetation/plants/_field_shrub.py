"""Low understory shoots and leaves near the forest floor."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.vegetation import Blade


@cache
def field_shrub(form, detailed, *, seed, length, width, height):
    rng = np.random.default_rng(seed + 73 * form)
    count = 48 if detailed else 14
    length *= 1 if detailed else 1.85
    width *= 1 if detailed else 1.85
    blade = Blade(length=length, width=width, widest=0.53, fold=0.21).mesh(2)
    patch = rng.uniform(0.033, 0.31, count)
    angle = rng.uniform(0, 2 * np.pi, count)
    heights = height * rng.uniform(0.44, 1.17, count)
    heights *= 1.12 - 1.22 * patch
    xy = np.column_stack((np.cos(angle), np.sin(angle))) * patch[:, None]
    rotation = Rotation.from_euler("ZX", np.c_[angle, rng.uniform(-0.27, 0.82, count)])
    mats = rotation.as_matrix()
    tips = np.c_[xy, heights]
    positions = np.einsum("kij,nj->kni", mats, blade["vertices"]) + tips[:, None]
    side = np.c_[-np.sin(angle), np.cos(angle), np.zeros(count)] * 0.0019
    twigs = np.stack((side, -side, tips - side * 0.25, tips + side * 0.25), axis=1)
    twig_faces = np.array(((0, 1, 2), (0, 2, 3))) + positions.shape[1]
    positions = np.concatenate((positions, twigs), axis=1)
    topology = np.vstack((blade["faces"], twig_faces))
    faces = topology[None] + np.arange(count)[:, None, None] * positions.shape[1]
    return positions.reshape(-1, 3), faces.reshape(-1, 3)
