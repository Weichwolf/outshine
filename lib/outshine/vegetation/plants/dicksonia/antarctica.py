"""Dense crowns and root-clad trunks of the Australian soft tree fern."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh, tube_mesh
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.tree_fern import compound_pinna, mount_pinnae

TAXON_ID = "outshine:taxon:wcvp:3146522"
ROOTS = "soft tree fern fibrous roots"
BASES = "soft tree fern old stipe bases"
RACHIS = "soft tree fern rachis"
PINNULES = "soft tree fern pinnules"

MATERIALS = {
    ROOTS: PlantMaterial((0.065, 0.039, 0.023), 0.96, detail="eucalypt fibrous bark"),
    BASES: PlantMaterial((0.111, 0.059, 0.027), 0.91),
    RACHIS: PlantMaterial((0.177, 0.131, 0.059), 0.75),
    PINNULES: PlantMaterial(
        (0.048, 0.133, 0.045), 0.58,
        transmission=0.31,
        backface=(0.085, 0.195, 0.081),
    ),
}


def caudex(meshes, height, bend, radius, variant, detailed):
    t = np.linspace(0, 1, 25 if detailed else 13)
    profile = radius * (
        0.77 + 0.56 * np.exp(-8 * t) + 0.21 * t**6 + 0.05 * np.sin(17 * t)
    )
    tube = tube_mesh(height, bend, profile, np.gradient(profile, t), 12 if detailed else 8)
    upright = Rotation.from_euler("X", np.pi / 2)
    meshes.add(ROOTS, upright.apply(tube["vertices"]), tube["faces"])

    rng = np.random.default_rng([0xDB1, variant])
    stations = np.linspace(0.69, 0.999, 34)
    centres = upright.apply(arc_frame(height, bend, 0, stations)[0])
    directions = np.arange(len(stations)) * 2.39996 + rng.uniform(-0.24, 0.24, len(stations))
    lengths = rng.uniform(0.048, 0.16, len(stations))
    for station, centre, heading, length in zip(
        stations, centres, directions, lengths, strict=True
    ):
        origin = centre + radius * 0.77 * np.array([-np.sin(heading), np.cos(heading), 0])
        stipe = axis_mesh(length, -0.56, 0.019 * station, 0.004, 4 if detailed else 2, 4)
        rotation = Rotation.from_euler("ZX", (heading, -0.12 - 0.75 * station**3))
        meshes.add(BASES, rotation.apply(stipe["vertices"]) + origin, stipe["faces"])
    return centres[-1]


@cache
def soft_tree_fern(variant, detailed):
    rng = np.random.default_rng([0xD1C5, variant])
    height = (1.05, 1.53, 2.14, 2.75)[variant] * rng.uniform(0.91, 1.09)
    radius = (0.12 + 0.027 * height) * rng.uniform(0.94, 1.13)
    bend = rng.uniform(-0.20, 0.18)
    fronds = rng.integers(19, 24)
    age = np.linspace(0, 1, fronds)
    headings = np.arange(fronds) * 2.39996 + rng.uniform(-0.26, 0.26, fronds)
    tilts = 0.52 + 0.63 * (1 - age) + rng.uniform(-0.12, 0.12, fronds)
    lengths = rng.uniform(1.98, 2.90, fronds) * (0.85 + 0.15 * age)
    curves = rng.uniform(-1.48, -1.20, fronds) - 0.15 * age

    meshes = MeshBuffers()
    crown = caudex(meshes, height, bend, radius, variant, detailed)
    pinnae = compound_pinna(detailed)
    for heading, tilt, length, curve, maturity in zip(
        headings, tilts, lengths, curves, age, strict=True
    ):
        rotation = Rotation.from_euler("ZX", (heading, tilt))
        offset = radius * (0.28 + 0.43 * maturity)
        origin = crown + offset * np.array([-np.sin(heading), np.cos(heading), -0.52])
        rachis = axis_mesh(length, curve, 0.012, 0.0008, 13 if detailed else 8, 5)
        meshes.add(RACHIS, rotation.apply(rachis["vertices"]) + origin, rachis["faces"])
        mount_pinnae(
            meshes, PINNULES, rng, origin, rotation, length, curve, pinnae,
            pairs=18, stipe_m=0.29, max_span_m=0.41, span_fraction=0.17,
        )
    products = {name: tuple(map(np.asarray, mesh)) for name, mesh in meshes.items()}
    extent = max(np.linalg.norm(points[:, :2], axis=1).max() for points, _ in products.values())
    return products, extent
