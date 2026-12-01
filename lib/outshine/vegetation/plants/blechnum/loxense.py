"""Small upright, once-pinnate terrestrial crowns of Blechnum loxense."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.curve_frame import arc_frame

TAXON_ID = "outshine:taxon:wcvp:3176058"
STOCK = "Blechnum loxense scaly stock"
RACHIS = "Blechnum loxense rachis"
STERILE = "Blechnum loxense sterile pinnae"
FERTILE = "Blechnum loxense fertile pinnae"

MATERIALS = {
    STOCK: PlantMaterial((0.071, 0.039, 0.022), 0.95),
    RACHIS: PlantMaterial((0.173, 0.063, 0.029), 0.84),
    STERILE: PlantMaterial(
        (0.054, 0.167, 0.031), 0.66,
        transmission=0.26,
        backface=(0.108, 0.197, 0.048),
    ),
    FERTILE: PlantMaterial(
        (0.094, 0.161, 0.041), 0.74,
        transmission=0.14,
        backface=(0.154, 0.087, 0.036),
    ),
}


@cache
def pinna(fertile, detailed):
    return Blade(
        length=1,
        width=1,
        widest=0.26,
        lobes=0,
        base_fill=0.61,
        bend=-0.12,
        fold=-1.1 if fertile else -0.50,
        fold_power=2,
        twist=0.04,
        petiole=0,
    ).mesh(4 if detailed else 2, across=1)


def pinnae(length, bend, first, pairs, fertile, detailed, rng):
    last = 0.905
    stations = np.repeat(np.linspace(first, last, pairs), 2)
    sides = np.tile((-1, 1), pairs)
    along = (stations - first) / (last - first)
    stations += 0.002 * sides
    envelope = np.interp(along, (0, 0.25, 0.48, 0.73, 1), (0.62, 0.95, 1.0, 0.86, 0.51))
    lengths = envelope * length * 0.112 * rng.uniform(0.92, 1.08, len(along))
    aspect = 0.088 if fertile else 0.147
    width_scale = 1.0 if detailed else 1.36
    widths = lengths * aspect * width_scale
    angles = sides * (1.19 - 0.43 * along)
    stations = np.r_[stations, last]
    lengths = np.r_[lengths, length * (1 - last)]
    widths = np.r_[widths, aspect * lengths[-1]]
    angles = np.r_[angles, 0.0]
    centre, tangent, lateral, normal = arc_frame(length, bend, 0.06, stations)
    cosine, sine = np.cos(angles)[:, None], np.sin(angles)[:, None]
    across = cosine * lateral - sine * tangent
    forward = sine * lateral + cosine * tangent
    frames = np.stack((across, forward, normal), axis=2)
    template = pinna(fertile, detailed)
    # The revolute margin bends by a fraction of its width.
    scale = np.column_stack((widths, lengths, widths))
    local = template["vertices"][None, :, :] * scale[:, None, :]
    points = np.einsum("nmi,nji->nmj", local, frames) + centre[:, None, :]
    offsets = np.arange(len(stations), dtype=np.int32) * len(template["vertices"])
    faces = template["faces"] + offsets[:, None, None]
    return points.reshape(-1, 3), faces.reshape(-1, 3)


def rootstock(meshes, height, variant, detailed):
    stock = axis_mesh(height, 0.08, 0.025, 0.018, 5, 9)
    stem = Rotation.from_euler("X", np.pi / 2).apply(stock["vertices"])
    theta = np.arctan2(stem[:, 1], stem[:, 0])
    ripple = 1 + 0.13 * np.sin(3 * theta + 45 * stem[:, 2] + variant)
    stem[:, :2] *= ripple[:, None]
    meshes.add(STOCK, stem, stock["faces"])
    rng = np.random.default_rng(0xC318 + variant)
    for i in range(24 if detailed else 10):
        length = rng.uniform(0.014, 0.030)
        blade = Blade(
            length=length,
            width=rng.uniform(0.003, 0.006),
            widest=0.39,
            lobes=0,
            base_fill=0.32,
            bend=-0.31,
            fold=-0.52,
            petiole=0,
        ).mesh(3 if detailed else 2)
        heading = 2.39996 * i + rng.uniform(-0.22, 0.22)
        lean = rng.uniform(-1.34, -0.72)
        z = rng.uniform(0.022, height)
        outward = np.array([-np.sin(heading), np.cos(heading), 0])
        radius = 0.024 - 0.006 * z / height
        offset = outward * radius + [0, 0, z]
        rotate = Rotation.from_euler("ZX", (heading, lean))
        meshes.add(RACHIS, rotate.apply(blade["vertices"]) + offset, blade["faces"])


@cache
def crown(variant, detailed):
    rng = np.random.default_rng(0xB1E5 + variant)
    meshes = MeshBuffers()
    crown_height = 0.065 + 0.022 * variant
    rootstock(meshes, crown_height, variant, detailed)
    for frond in range(6 + variant):
        fertile = frond in (1, 4) and variant != 0
        length = rng.uniform(0.33, 0.47) + 0.013 * variant
        first = rng.uniform(0.26, 0.37)
        pairs = int(rng.integers(18, 24))
        bend = rng.uniform(-0.39, -0.16) if fertile else rng.uniform(-0.67, -0.35)
        tilt = rng.uniform(1.29, 1.49) if fertile else rng.uniform(0.81, 1.25)
        heading = 2.39996 * frond + rng.uniform(-0.30, 0.30)
        rotate = Rotation.from_euler("ZX", (heading, tilt))
        origin = [0.012 * np.cos(heading), 0.012 * np.sin(heading), crown_height]
        axis = axis_mesh(length, bend, 0.0027, 0.00045, 12 if detailed else 6, 5)
        meshes.add(RACHIS, rotate.apply(axis["vertices"]) + origin, axis["faces"])
        points, faces = pinnae(
            length,
            bend,
            first,
            pairs if detailed else 14,
            fertile,
            detailed,
            np.random.default_rng(rng.integers(2**32)),
        )
        meshes.add(
            FERTILE if fertile else STERILE, rotate.apply(points) + origin, faces
        )
    radius = max(
        np.linalg.norm(np.asarray(points)[:, :2], axis=1).max()
        for points, _ in meshes.values()
    )
    return meshes, float(radius)
