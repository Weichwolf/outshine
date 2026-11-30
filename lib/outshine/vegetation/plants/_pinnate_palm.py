"""Compound palm leaves mounted on a curved petiole and rachis."""

from functools import cache

import numpy as np

from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.curve_frame import arc_frame


@cache
def pinna_mesh(detailed):
    return Blade(
        length=1.0, width=0.22, widest=0.45, bend=-0.36, fold=0.17, petiole=0
    ).mesh(4 if detailed else 3)


def pinnate_frond(
    meshes,
    origin,
    rotation,
    rng,
    *,
    length,
    bend,
    petiole,
    pinnae,
    width,
    reach,
    droop,
    detailed,
    rachis,
    foliage,
):
    axis = axis_mesh(length, bend, 0.041, 0.0013, 19 if detailed else 8, 6)
    meshes.add(rachis, rotation.apply(axis["vertices"]) + origin, axis["faces"])
    petiole_fraction = petiole / length
    stations = np.linspace(petiole_fraction + 0.013, 0.986, pinnae)
    jitter = rng.uniform(-0.0031, 0.0031, 2 * pinnae)
    shape = rng.uniform(0.84, 1.16, (2 * pinnae, 2))
    step = 1 if detailed else 4
    indices = np.arange(0, 2 * pinnae).reshape((-1, 2))[::step].ravel()
    sides = np.where(indices % 2, 1, -1)
    t = np.repeat(stations, 2)[indices] + jitter[indices]
    fraction = (t - petiole_fraction) / (1 - petiole_fraction)
    twist = rng.uniform(-0.21, 0.21)
    centre, tangent, lateral, normal = arc_frame(length, bend, twist, t)
    span = reach * np.interp(
        fraction, [0, 0.12, 0.44, 0.74, 1], [0.32, 0.81, 1, 0.74, 0.31]
    )
    span *= shape[indices, 0]
    breadth = width * np.interp(
        fraction, [0, 0.21, 0.50, 0.78, 1], [0.18, 0.73, 1.0, 0.62, 0.27]
    )
    breadth *= shape[indices, 1] * (1.0 if detailed else 2.45)
    hang = droop * (0.61 + 0.39 * np.sin(np.pi * fraction))
    forward = (
        (sides * np.cos(hang))[:, None] * lateral
        - np.sin(hang)[:, None] * normal
        + (0.13 + 0.42 * fraction**2)[:, None] * tangent
    )
    forward /= np.linalg.norm(forward, axis=1, keepdims=True)
    across = tangent - np.sum(tangent * forward, axis=1)[:, None] * forward
    across *= -sides[:, None] / np.linalg.norm(across, axis=1, keepdims=True)
    pinna_normal = np.cross(across, forward)
    frames = np.stack((across, forward, pinna_normal), axis=-1)
    blade = pinna_mesh(detailed)
    vertices = blade["vertices"]
    scales = np.column_stack((breadth / 0.22, span, span))
    mounted = np.einsum("nij,nmj->nmi", frames, vertices[None] * scales[:, None])
    mounted += centre[:, None]
    offsets = np.arange(len(t), dtype=np.int32) * len(vertices)
    meshes.add(
        foliage,
        rotation.apply(mounted.reshape(-1, 3)) + origin,
        (blade["faces"] + offsets[:, None, None]).reshape(-1, 3),
    )
