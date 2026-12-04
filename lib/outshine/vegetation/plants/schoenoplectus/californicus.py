"""Slender junco culms with lateral-looking panicles."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.tube_topology import close_rings

TAXON_ID = "outshine:taxon:wcvp:262943"
CULM = "junco culm"
SENESCENT_CULM = "junco senescent culm"
BRANCH = "junco panicle branch"
PANICLE = "junco spikelets"
MATERIALS = {
    CULM: PlantMaterial((0.12, 0.218, 0.054), 0.64, transmission=0.14, smooth=True),
    SENESCENT_CULM: PlantMaterial(
        (0.36, 0.27, 0.09), 0.75, transmission=0.10, smooth=True
    ),
    BRANCH: PlantMaterial((0.117, 0.184, 0.055), 0.68),
    PANICLE: PlantMaterial((0.213, 0.106, 0.049), 0.80),
}
HEAD_STATION = 0.972
SPIKELET_LENGTH_M = 0.010


@cache
def panicle(detailed):
    meshes = MeshBuffers()
    radius = 0.0018 if detailed else 0.0030
    head = axis_mesh(SPIKELET_LENGTH_M, 0.1, radius, 0.55 * radius, 2, 3)
    offsets = (0.0, -0.006, -0.013) if detailed else (-0.006,)
    for i in range(6):
        phase = i * 2.39996
        radial = np.array([np.cos(phase), np.sin(phase), 0.0])
        lateral = np.array([radial[1], -radial[0], 0.0])
        axis = 0.96 * radial + [0, 0, 0.28 if i % 2 else -0.28]
        frame = np.stack((lateral, axis, np.cross(lateral, axis)))
        branch = axis_mesh(0.024 + 0.005 * i, -0.23, 0.0009, 0.00045, 2, 3)
        if detailed:
            meshes.add(BRANCH, branch["vertices"] @ frame, branch["faces"])
        tip = branch["vertices"][-1]
        for advance in offsets:
            head_base = tip + [0.002, advance, 0.0]
            meshes.add(PANICLE, (head["vertices"] + head_base) @ frame, head["faces"])
    return {name: (np.asarray(v), np.asarray(f)) for name, (v, f) in meshes.items()}


def culm(meshes, material, centres, t, direction, radius):
    angle = np.arange(6) * (np.pi / 3)
    lateral = np.array([direction[1], -direction[0]])
    normals = np.column_stack(
        (
            np.cos(angle)[:, None] * direction + np.sin(angle)[:, None] * lateral,
            np.zeros(len(angle)),
        )
    )
    # The rounded base becomes bluntly triangular toward the inflorescence.
    section = 1 + 0.19 * t[:, None] * np.cos(3 * angle)
    radii = radius * (1 - 0.46 * t) * np.clip((1 - t) / 0.028, 0.08, 1)
    surface = centres[:, None, :] + (radii[:, None] * section)[..., None] * normals
    topology = close_rings(
        surface,
        np.broadcast_to(normals, surface.shape),
        centres,
        np.broadcast_to([0, 0, 1], centres.shape),
    )
    meshes.add(material, surface.reshape(-1, 3), topology["faces"][: -2 * len(angle)])


def shoot(
    above, below, root, bed, depth, size, direction, clearance, *,
    emergent_height_m=None, senescent=False, detailed_panicle=True,
):
    height = 1.10 + 0.89 * size
    if emergent_height_m is not None:
        low, high = emergent_height_m
        height = depth + low + (high - low) * size
    lean = height * (0.016 + 0.067 * size)
    if depth >= height or clearance <= lean + 0.065:
        return

    def centres(t):
        return np.column_stack(
            (root + lean * t[:, None] ** 2 * direction, bed + height * t)
        )

    split = depth / height
    radius = 0.0022 + 0.0022 * size
    wet = np.linspace(0, split, 5)
    tip_start = max(HEAD_STATION, 0.5 * (1 + split))
    dry = np.r_[np.linspace(split, tip_start, 6), 1.0]
    material = SENESCENT_CULM if senescent else CULM
    culm(below, material, centres(wet), wet, direction, radius)
    culm(above, material, centres(dry), dry, direction, radius)

    if size > 0.52 and split < HEAD_STATION - 0.045:
        anchor = centres(np.array([HEAD_STATION]))[0]
        lateral = np.array([-direction[1], direction[0]])
        rotation = np.eye(3)
        rotation[:2, :2] = np.stack((direction, lateral))
        for name, (vertices, faces) in panicle(detailed_panicle).items():
            above.add(name, vertices @ rotation + anchor, faces)
