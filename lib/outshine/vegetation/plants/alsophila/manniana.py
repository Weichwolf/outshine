"""Compound crowns of the African spiny tree fern, Alsophila manniana."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh, tube_mesh
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.tree_fern import compound_pinna, mount_pinnae

TAXON_ID = "outshine:taxon:wcvp:3159534"
CAUDEX = "tree fern caudex"
RACHIS = "tree fern rachis"
PINNULES = "tree fern pinnules"

MATERIALS = {
    CAUDEX: PlantMaterial((0.055, 0.044, 0.027), 0.91, detail="eucalypt fibrous bark"),
    RACHIS: PlantMaterial((0.121, 0.084, 0.035), 0.74),
    PINNULES: PlantMaterial(
        (0.063, 0.165, 0.025), 0.68,
        transmission=0.37,
        backface=(0.119, 0.221, 0.056),
    ),
}


def _caudex(meshes, rng, height, bend, detailed):
    stations = np.linspace(0, 1, 25 if detailed else 11)
    radius = 0.051 + 0.033 * np.exp(-25 * stations)
    radius += 0.013 * stations**12 + 0.003 * np.sin(24 * stations)
    wood = tube_mesh(
        height, bend, radius, np.gradient(radius, stations), 10 if detailed else 7
    )
    upright = Rotation.from_euler("X", np.pi / 2)
    meshes.add(CAUDEX, upright.apply(wood["vertices"]), wood["faces"])
    for index, t in enumerate(np.linspace(0.40, 0.994, 29 if detailed else 12)):
        length = rng.uniform(0.038, 0.087) * (0.55 + 0.45 * t**4)
        heading = index * 2.39996
        scar = axis_mesh(length, -0.69, rng.uniform(0.008, 0.014), 0.0025, 3, 4)
        origin = upright.apply(arc_frame(height, bend, 0, t)[0])
        origin[:2] += 0.044 * np.array([-np.sin(heading), np.cos(heading)])
        lean = Rotation.from_euler("ZX", (heading, -0.55))
        meshes.add(CAUDEX, lean.apply(scar["vertices"]) + origin, scar["faces"])
    return upright.apply(arc_frame(height, bend, 0, 1)[0])


@cache
def spiny_tree_fern(variant, detailed):
    rng = np.random.default_rng([0xFE22, variant])
    height = rng.uniform(1.65, 4.6)
    bend = rng.uniform(-0.24, 0.17)
    fronds = rng.integers(11, 15)
    headings = np.arange(fronds) * 2.39996 + rng.uniform(-0.36, 0.36, fronds)
    ages = np.linspace(0, 1, fronds)
    tilts = 0.38 + 0.87 * ages**2 + rng.uniform(-0.13, 0.17, fronds)
    lengths = rng.uniform(2.12, 2.88, fronds) * (1.0 - 0.39 * ages**3)
    curvature = rng.uniform(-1.51, -1.19, fronds)
    attachments = rng.uniform(-0.075, -0.017, (fronds, 3))
    attachments[:, :2] += 0.046
    meshes = MeshBuffers()
    # Keep the two detail levels on the same stem and phyllotaxis.
    crown = _caudex(
        meshes, np.random.default_rng([variant, 0xCA7]), height, bend, detailed
    )
    pinnae = compound_pinna(detailed)
    for heading, tilt, length, curve, offset in zip(
        headings, tilts, lengths, curvature, attachments, strict=True
    ):
        rotation = Rotation.from_euler("ZX", (heading, tilt))
        origin = crown + offset
        rachis = axis_mesh(length, curve, 0.010, 0.00065, 11 if detailed else 7, 5)
        meshes.add(RACHIS, rotation.apply(rachis["vertices"]) + origin, rachis["faces"])
        mount_pinnae(meshes, PINNULES, rng, origin, rotation, length, curve, pinnae)
    products = {name: tuple(map(np.asarray, mesh)) for name, mesh in meshes.items()}
    extent = max(
        np.linalg.norm(points[:, :2], axis=1).max() for points, _ in products.values()
    )
    return products, extent
