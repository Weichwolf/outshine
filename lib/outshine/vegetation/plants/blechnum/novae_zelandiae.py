"""Fronds of the New Zealand kiokio, from a short creeping rhizome."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.curve_frame import arc_frame

TAXON_ID = "outshine:taxon:wcvp:3176084"
RACHIS = "kiokio rachis"
STERILE = "kiokio sterile pinnae"
FERTILE = "kiokio fertile pinnae"

MATERIALS = {
    RACHIS: PlantMaterial((0.234, 0.099, 0.081), 0.79),
    STERILE: PlantMaterial(
        (0.082, 0.222, 0.038), 0.59,
        transmission=0.3,
        backface=(0.119, 0.243, 0.065),
    ),
    FERTILE: PlantMaterial(
        (0.124, 0.189, 0.045), 0.72,
        transmission=0.17,
        backface=(0.183, 0.099, 0.052),
    ),
}


@cache
def pinna_surface(detailed, fertile):
    return Blade(
        length=1,
        width=0.16,
        widest=0.38,
        lobes=0,
        base_fill=0.43,
        bend=-0.16 if fertile else -0.24,
        fold=-0.14,
        petiole=0,
    ).mesh(6 if detailed else 3, across=1)


def frond_pinnae(length, bend, pairs, fertile, rng, detailed):
    first, last = (0.19, 0.94) if fertile else (0.23, 0.93)
    stations = np.repeat(np.linspace(first, last, pairs), 2)
    sides = np.tile((-1, 1), pairs)
    stations += sides * 0.003
    s = (stations - first) / (last - first)
    envelope = np.interp(
        s, (0, 0.18, 0.40, 0.55, 0.75, 0.92, 1), (0.10, 0.43, 0.87, 1, 0.72, 0.28, 0.10)
    )
    lengths = length * 0.158 * envelope * rng.uniform(0.91, 1.09, len(stations))
    widths = (
        np.clip(0.045 * lengths, 0.0018, 0.0052)
        if fertile
        else np.clip(0.172 * lengths, 0.007, 0.027)
    )
    angles = sides * (1.39 - 0.47 * s)
    stations = np.r_[stations, last]
    lengths = np.r_[lengths, length * (1 - last)]
    widths = np.r_[widths, 0.004 if fertile else 0.015]
    angles = np.r_[angles, 0.0]
    centre, tangent, lateral, normal = arc_frame(length, bend, 0.17, stations)
    cosine, sine = np.cos(angles)[:, None], np.sin(angles)[:, None]
    across = cosine * lateral - sine * tangent
    forward = sine * lateral + cosine * tangent
    frames = np.stack((across, forward, normal), axis=2)
    scale = np.column_stack((widths / 0.16, lengths, lengths))
    pinna = pinna_surface(detailed, fertile)
    local = pinna["vertices"][None, :, :] * scale[:, None, :]
    points = np.einsum("nmi,nji->nmj", local, frames) + centre[:, None, :]
    offsets = np.arange(len(stations), dtype=np.int32) * len(pinna["vertices"])
    return points.reshape(-1, 3), (pinna["faces"] + offsets[:, None, None]).reshape(
        -1, 3
    )


@cache
def kiokio(variant, detailed):
    rng = np.random.default_rng(0xB0A6 + variant)
    meshes = MeshBuffers()
    for frond in range(6 + variant):
        fertile = frond in (0, 5) and variant != 0
        length = rng.uniform(0.77, 1.13) * (1 + 0.074 * variant)
        pairs = int(np.clip(length * 24, 18, 34))
        bend = rng.uniform(-1.50, -1.02) if not fertile else rng.uniform(-0.76, -0.55)
        lean = rng.uniform(0.98, 1.28) if not fertile else rng.uniform(1.30, 1.45)
        heading = 2.39996 * frond + rng.uniform(-0.18, 0.18)
        rotation = Rotation.from_euler("ZX", (heading, lean))
        origin = np.array((0.025 * np.cos(heading), 0.025 * np.sin(heading), 0.0))
        veins = axis_mesh(length, bend, 0.0048, 0.0007, 14 if detailed else 8, 5)
        meshes.add(RACHIS, rotation.apply(veins["vertices"]) + origin, veins["faces"])
        points, faces = frond_pinnae(length, bend, pairs, fertile, rng, detailed)
        meshes.add(
            FERTILE if fertile else STERILE, rotation.apply(points) + origin, faces
        )
    radius = max(
        np.linalg.norm(np.asarray(points)[:, :2], axis=1).max()
        for points, _ in meshes.values()
    )
    return meshes, float(radius)
