"""Forking, rhizomatous ʻuluhe fronds with finely divided terminal pinnae."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.curve_frame import arc_frame

TAXON_ID = "outshine:taxon:wcvp:3143186"
RACHIS = "uluhe rachis"
LEAF = "uluhe pinnules"

MATERIALS = {
    RACHIS: PlantMaterial((0.126, 0.112, 0.035), 0.78),
    LEAF: PlantMaterial(
        (0.092, 0.217, 0.049), 0.61, transmission=0.31,
        backface=(0.136, 0.217, 0.101),
    ),
}


@cache
def pinnule(detailed):
    return Blade(
        length=1, width=0.16, widest=0.31, lobes=0, bend=0.11,
        fold=-0.12, base_fill=0.65, petiole=0,
    ).mesh(3 if detailed else 2, across=1)


def rachis(meshes, root, heading, pitch, length, bend, radius, detailed):
    rotation = Rotation.from_euler("ZX", (heading, pitch))
    tube = axis_mesh(length, bend, radius, 0.33 * radius, 6 if detailed else 4, 4)
    meshes.add(RACHIS, root + rotation.apply(tube["vertices"]), tube["faces"])
    tip, _, _, _ = arc_frame(length, bend, 0, 1)
    return rotation, root + rotation.apply(tip)


def terminal_pinna(meshes, rng, root, heading, pitch, length, detailed):
    bent = rng.uniform(-0.37, -0.14)
    rotation, _ = rachis(meshes, root, heading, pitch, length, bent, 0.0011, detailed)
    pair_count = max(5, int(length / 0.014))
    station = np.repeat(np.linspace(0.12, 0.97, pair_count), 2)
    sides = np.tile((-1, 1), pair_count)
    envelope = np.interp(station, (0.12, 0.29, 0.70, 0.97), (0.65, 1, 0.94, 0.36))
    length_m = 0.012 + envelope * rng.uniform(0.020, 0.030, size=len(station))
    width_m = rng.uniform(0.003, 0.005, size=len(station))
    if not detailed:
        pair = np.arange(pair_count)
        keep = np.repeat((pair % 2 == 0) | (pair == pair_count - 1), 2)
        station, sides, length_m, width_m = (
            values[keep] for values in (station, sides, length_m, width_m)
        )
        width_m *= 1.6
    centre, tangent, lateral, normal = arc_frame(length, bent, 0.11, station)
    turn = sides * (1.25 - 0.62 * station)
    sin, cos = np.sin(turn)[:, None], np.cos(turn)[:, None]
    across = cos * lateral - sin * tangent
    forward = sin * lateral + cos * tangent
    frames = np.stack((across, forward, normal), axis=2)
    blade = pinnule(detailed)
    dimensions = np.column_stack((width_m / 0.16, length_m, length_m))
    vertices = blade["vertices"][None] * dimensions[:, None]
    local = np.einsum("nmi,nji->nmj", vertices, frames) + centre[:, None]
    offsets = len(blade["vertices"]) * np.arange(len(station), dtype=np.int32)
    faces = (blade["faces"] + offsets[:, None, None]).reshape(-1, 3)
    meshes.add(LEAF, root + rotation.apply(local.reshape(-1, 3)), faces)


@cache
def uluhe(variant, detailed):
    rng = np.random.default_rng(0x41B9 + variant)
    meshes = MeshBuffers()
    for frond in range(4):
        heading = 2.39996 * frond + rng.uniform(-0.38, 0.38)
        root = np.array([0.13 * np.cos(heading), 0.13 * np.sin(heading), 0])
        _, fork = rachis(
            meshes, root, heading, rng.uniform(0.89, 1.20),
            rng.uniform(0.37, 0.59), -0.49, 0.0028, detailed,
        )
        for side in (-1, 1):
            branch = heading + side * rng.uniform(0.55, 0.85)
            _, tip = rachis(
                meshes, fork, branch, rng.uniform(0.05, 0.31),
                rng.uniform(0.16, 0.26), -0.18, 0.0018, detailed,
            )
            for fan in (-1, 1):
                terminal_pinna(
                    meshes, rng, tip, branch + fan * rng.uniform(0.39, 0.67),
                    rng.uniform(-0.16, 0.20), rng.uniform(0.20, 0.34), detailed,
                )
    radius = max(
        np.linalg.norm(np.asarray(vertices)[:, :2], axis=1).max()
        for vertices, _ in meshes.values()
    )
    return meshes, float(radius)
