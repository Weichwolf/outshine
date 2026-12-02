"""Rounded carbonate concretions with irregular septarian joints."""

import numpy as np

from .granodiorite import cube_surface

SEPTARIAN_RIND = "septarian concretion rind"
SEPTARIAN_JOINT = "weathered calcite joint"


def carved_concretion(record, seed):
    """Return a closed ellipsoid in local XY, its vertical fraction and joint mask."""
    cube, faces = cube_surface(20)
    direction = cube / np.linalg.norm(cube, axis=1, keepdims=True)
    rng = np.random.default_rng(seed ^ record.identifier)
    poles = rng.normal(size=(rng.integers(9, 17), 3))
    poles /= np.linalg.norm(poles, axis=1, keepdims=True)
    # Angular Voronoi boundaries approximate the polygonal joints on the rind.
    phase = rng.uniform(-np.pi, np.pi, 3)
    frequencies = [[5.3, 7.8, 17.0], [7.1, 11.0, -6.3], [9.1, -6.4, 11.0]]
    waves = np.sin(direction @ frequencies + phase)
    warped = direction + 0.035 * waves
    scores = warped @ poles.T
    nearest = np.argpartition(scores, -2, axis=1)[:, -2:]
    edges = poles[nearest[:, 1]] - poles[nearest[:, 0]]
    gap = np.abs(np.sum(edges * warped, axis=1))
    gap /= np.linalg.norm(edges, axis=1)
    joint = np.exp(-(gap / 0.052) ** 2)
    # The weathered rind obscures some segments of the filled fractures.
    joint *= np.clip(0.71 + 0.37 * waves[:, 0] + 0.22 * waves[:, 1], 0.13, 1.0)
    form = np.sin(direction @ [3.4, -4.2, 2.8] + phase[0])
    scale = 1 + (0.070 - 0.052 * record.roundness) * form + 0.012 * waves[:, 2] - 0.022 * joint
    points = direction * scale[:, None]
    xy = points[:, :2] * [record.radius_along_m, record.radius_across_m]
    height = points[:, 2]
    height = (height - height.min()) / np.ptp(height)
    return xy, height, faces, joint.astype("f4")
