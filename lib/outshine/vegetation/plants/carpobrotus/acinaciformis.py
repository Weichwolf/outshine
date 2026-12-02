"""Carpobrotus acinaciformis, with opposite, sabre-shaped succulent leaves."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.flower_head import flower_disc, radial_rays

TAXON_ID = "outshine:taxon:wcvp:2701237"
LEAF = "elandsvy succulent leaves"
RAY = "elandsvy magenta staminodes"
INNER = "elandsvy inner staminodes"
CENTRE = "elandsvy yellow anthers"
MATERIALS = {
    LEAF: PlantMaterial((0.071, 0.148, 0.039), 0.50, transmission=0.09),
    RAY: PlantMaterial((0.57, 0.029, 0.235), 0.56, transmission=0.22),
    INNER: PlantMaterial((0.66, 0.096, 0.32), 0.55, transmission=0.22),
    CENTRE: PlantMaterial((0.65, 0.52, 0.16), 0.76),
}


def succulent_leaf(length, bearing, detailed):
    t = np.array((0.0, 0.24, 0.53, 0.79, 1.0)) if detailed else np.array((0.0, 0.52, 1.0))
    rim = np.interp(t, (0.0, 0.22, 0.53, 0.79, 1.0), (0.39, 1, 0.86, 0.53, 0.024))
    along = np.array((np.cos(bearing), np.sin(bearing)))
    across = np.array((-along[1], along[0]))
    xy = length * (0.82 * t)[:, None, None] * along
    xy = xy + (0.106 * length * rim)[:, None, None] * np.array([-1, 1, 0])[None, :, None] * across
    height = length * (0.86 * t - 0.34 * t**2)
    z = height[:, None] + (0.18 * length * rim)[:, None] * np.array((-0.30, -0.30, 0.70))
    vertices = np.concatenate((xy, z[..., None]), axis=-1).reshape(-1, 3)
    ring = 3 * np.arange(len(t) - 1)[:, None]
    near = ring + np.arange(3)
    side = ring + np.array((1, 2, 0))
    sides = np.stack((near, side, near + 3, side, side + 3, near + 3), axis=-1)
    caps = ((2, 1, 0), tuple(range(len(vertices) - 3, len(vertices))))
    return vertices, np.vstack((sides.reshape(-1, 3), caps))


@cache
def template(variant, detailed):
    """A dense section of a trailing mat and its seasonal flower heads."""
    rng = np.random.default_rng(306319 + variant)
    foliage, bloom = MeshBuffers(), MeshBuffers()
    for arm in range(6):
        bearing = arm * 2.39996 + rng.uniform(-0.24, 0.24)
        direction = np.array((np.cos(bearing), np.sin(bearing), 0))
        length = rng.uniform(0.21, 0.36)
        for station, t in enumerate(np.linspace(0.12, 1.0, 5)):
            node = direction * (length * t) + [0, 0, 0.010 + 0.018 * t]
            pair = bearing + rng.uniform(0.71, 1.46)
            measure = rng.uniform(0.047, 0.090)
            if not detailed and station not in (1, 4):
                continue
            for angle in (pair, pair + np.pi):
                leaf, faces = succulent_leaf(measure, angle, detailed)
                foliage.add(LEAF, leaf + node, faces)
        if arm >= 3 + variant % 2:
            continue
        foot = direction * (length * 0.76) + [0, 0, 0.011]
        stalk = rng.uniform(0.075, 0.135)
        axis = axis_mesh(stalk, 0, 0.0043, 0.0035, 2, 4)
        bloom.add(LEAF, axis["vertices"][:, (0, 2, 1)] * [1, -1, 1] + foot, axis["faces"])
        peak = foot + [0, 0, stalk]
        radius = rng.uniform(0.043, 0.058)
        phase = rng.uniform(0, 2 * np.pi)
        for name, count, inner, outer, width, rise, offset in (
            (RAY, 48 if detailed else 13, 0.010, radius, 0.0042, 0.011, 0),
            (INNER, 44 if detailed else 0, 0.008, 0.79 * radius, 0.0032, 0.014, 0.04),
        ):
            if count:
                points, faces = radial_rays(count, inner, outer, width, rise, phase + offset, detailed=detailed)
                bloom.add(name, points + peak, faces.reshape(-1, 3))
        points, faces = flower_disc(0.011, 0.006, phase)
        bloom.add(CENTRE, points + peak, faces)
    return foliage, bloom
