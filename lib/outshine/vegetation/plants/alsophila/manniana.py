"""Compound crowns of the African spiny tree fern, Alsophila manniana."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh, tube_mesh
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.curve_frame import arc_frame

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


def _mount_pinnae(meshes, rng, origin, rotation, length, bend, template):
    pairs = 14
    stipe = 0.45 / length
    t = np.repeat(np.linspace(stipe + 0.02, 0.968, pairs), 2)
    side = np.tile((-1, 1), pairs)
    t += np.where(side < 0, -0.005, 0.005) + rng.uniform(-0.009, 0.009, len(t))
    s = (t - stipe) / (1 - stipe)
    span = np.interp(s, [0, 0.19, 0.49, 0.79, 1], [0.72, 1, 0.79, 0.49, 0.09])
    span *= min(0.47, 0.185 * length) * rng.uniform(0.94, 1.06, len(t))
    twist = rng.uniform(-0.50, 0.50)
    centre, tangent, lateral, normal = arc_frame(length, bend, twist, t)
    angle = side * (np.deg2rad(78) - 0.54 * s)
    forward = np.sin(angle)[:, None] * lateral + np.cos(angle)[:, None] * tangent
    across = np.cos(angle)[:, None] * lateral - np.sin(angle)[:, None] * tangent
    frames = np.stack((across, forward, normal), axis=-1)
    vertices, faces = template
    mounted = np.einsum("mj,nij->nmi", vertices, frames) * span[:, None, None]
    mounted += centre[:, None, :]
    offsets = np.arange(len(span), dtype=np.int32) * len(vertices)
    meshes.add(
        PINNULES,
        rotation.apply(mounted.reshape(-1, 3)) + origin,
        (faces + offsets[:, None, None]).reshape(-1, 3),
    )


@cache
def _pinna(detailed):
    if not detailed:
        blade = Blade(
            length=1,
            width=0.33,
            widest=0.30,
            lobes=5,
            lobe_depth=0.41,
            base_fill=0.30,
            bend=-0.57,
            fold=0.20,
            petiole=0,
        ).mesh(8)
        return blade["vertices"], blade["faces"]

    meshes = MeshBuffers()
    midrib = axis_mesh(1, -0.57, 0.006, 0.0015, 9, 4)
    meshes.add(PINNULES, midrib["vertices"], midrib["faces"])
    pinnule = Blade(
        length=1,
        width=0.37,
        widest=0.33,
        lobes=3,
        lobe_depth=0.30,
        base_fill=0.44,
        bend=-0.16,
        fold=0.26,
        petiole=0,
    ).mesh(6)
    for index, t in enumerate(np.linspace(0.035, 0.92, 19)):
        centre, tangent, lateral, normal = arc_frame(1, -0.57, 0, t)
        frame = np.stack((lateral, tangent, normal), axis=-1)
        side = (-1) ** index
        angle = side * (1.29 - 0.42 * t)
        reach = np.interp(t, [0, 0.18, 0.58, 1], [0.16, 0.24, 0.20, 0.045])
        vertices = pinnule["vertices"] * reach
        points = Rotation.from_euler("Z", angle).apply(vertices)
        meshes.add(PINNULES, points @ frame.T + centre, pinnule["faces"])
    tip = Blade(length=0.19, width=0.049, bend=-0.18, petiole=0).mesh(6)
    centre, tangent, lateral, normal = arc_frame(1, -0.57, 0, 0.82)
    frame = np.stack((lateral, tangent, normal), axis=-1)
    meshes.add(PINNULES, tip["vertices"] @ frame.T + centre, tip["faces"])
    return tuple(map(np.asarray, meshes[PINNULES]))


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
    pinnae = _pinna(detailed)
    for heading, tilt, length, curve, offset in zip(
        headings, tilts, lengths, curvature, attachments, strict=True
    ):
        rotation = Rotation.from_euler("ZX", (heading, tilt))
        origin = crown + offset
        rachis = axis_mesh(length, curve, 0.010, 0.00065, 11 if detailed else 7, 5)
        meshes.add(RACHIS, rotation.apply(rachis["vertices"]) + origin, rachis["faces"])
        _mount_pinnae(meshes, rng, origin, rotation, length, curve, pinnae)
    products = {name: tuple(map(np.asarray, mesh)) for name, mesh in meshes.items()}
    extent = max(
        np.linalg.norm(points[:, :2], axis=1).max() for points, _ in products.values()
    )
    return products, extent
