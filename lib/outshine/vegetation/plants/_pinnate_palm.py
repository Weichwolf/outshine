"""Compound palm leaves mounted on a curved petiole and rachis."""

from functools import cache

import numpy as np

from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.tube_topology import close_rings

STIPE_BURIAL_M = 0.07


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
    basal_radius=0.041,
):
    axis = axis_mesh(length, bend, basal_radius, 0.0013, 19 if detailed else 8, 6)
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


def stipe_profile(rings, height, top_taper, shoulder_width):
    t = rings / height
    shoulder = shoulder_width * np.sin(np.pi * t) ** 2
    taper = 1.0 - top_taper * t**1.17 + 0.28 * np.exp(-rings / 0.34)
    return taper + shoulder


def stipe_mesh(
    meshes,
    height,
    radius,
    lean,
    wave,
    detailed,
    rng,
    *,
    bark,
    leaf_scars,
    spacing=(0.12, 0.28),
    top_taper=0.27,
    shoulder_width=0.22,
    measured_dbh=False,
):
    scars = np.cumsum(rng.uniform(*spacing, int(height / 0.11)))
    scars = scars[(scars > 0.27) & (scars < height - 0.09)]
    if not detailed:
        scars = scars[::4]
    rings = np.unique(np.r_[0.0, 0.035, 0.10, scars, scars + 0.025, height])
    t = rings / height
    profile = stipe_profile(rings, height, top_taper, shoulder_width)
    if measured_dbh:
        breast_height = min(1.3 + STIPE_BURIAL_M, height)
        radius /= stipe_profile(breast_height, height, top_taper, shoulder_width)
    bark_mark = 0.05 * np.isin(rings, scars)
    size = radius * (profile + bark_mark)
    xy = t[:, None] ** 1.35 * lean + np.sin(2 * np.pi * t[:, None]) * wave
    axis = np.column_stack((xy, rings - STIPE_BURIAL_M))
    sides = 14 if detailed else 8
    angle = np.arange(sides) * (2 * np.pi / sides)
    radial = np.column_stack((np.cos(angle), -np.sin(angle), np.zeros(sides)))
    rib = 1 + 0.037 * np.cos(3 * angle - 4 * t[:, None])
    surface = axis[:, None] + (size[:, None] * rib)[..., None] * radial
    surface[..., 2] += (0.011 * np.sin(angle))[None] * np.sin(np.pi * t**0.14)[:, None]
    along = np.gradient(surface, rings, axis=0)
    around = np.roll(surface, -1, axis=1) - np.roll(surface, 1, axis=1)
    normals = np.cross(along, around)
    normals /= np.linalg.norm(normals, axis=2, keepdims=True)
    tube = close_rings(surface, normals, axis, np.broadcast_to((0, 0, 1), axis.shape))
    faces = tube["faces"]
    band = np.isin(rings[:-1], scars)
    mask = np.r_[np.repeat(band, 2 * sides), np.zeros(2 * sides, dtype=bool)]
    for material, keep in ((bark, ~mask), (leaf_scars, mask)):
        if not keep.any():
            continue
        used, indices = np.unique(faces[keep], return_inverse=True)
        meshes.add(material, tube["vertices"][used], indices.reshape(-1, 3))
    return axis[-1]
