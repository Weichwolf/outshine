"""Broad, channelled leaves of the terrestrial restinga form."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial

TAXON_ID = "outshine:taxon:wcvp:255337"
PROFILE = "neoregelia-cruenta-1"

LEAF = "neoregelia cruenta leaf"
YOUNG = "neoregelia cruenta inner leaf"
FLUSH = "neoregelia cruenta pigment margin"
TIP = "neoregelia cruenta crimson tip"
DRY = "neoregelia cruenta dry leaf"
MATERIALS = {
    LEAF: PlantMaterial(
        (0.128, 0.194, 0.055), 0.62, transmission=0.18, detail="leaf", smooth=True
    ),
    YOUNG: PlantMaterial(
        (0.164, 0.210, 0.063), 0.57, transmission=0.20, detail="leaf", smooth=True
    ),
    FLUSH: PlantMaterial(
        (0.173, 0.103, 0.045), 0.59, transmission=0.17, detail="leaf", smooth=True
    ),
    TIP: PlantMaterial(
        (0.258, 0.052, 0.042), 0.61, transmission=0.17, detail="leaf", smooth=True
    ),
    DRY: PlantMaterial(
        (0.224, 0.142, 0.066), 0.90, transmission=0.15, detail="leaf", smooth=True
    ),
}
GOLDEN_ANGLE = np.pi * (3 - np.sqrt(5))
FACES = np.array([[0, 3, 1], [1, 3, 4], [1, 4, 2], [2, 4, 5]])


@cache
def rosette(variant, detailed):
    """Return the same outline, insertions and pigment pattern at each LOD."""
    rng = np.random.default_rng(255337 + 97 * variant)
    meshes = MeshBuffers()
    count = (14, 20, 17, 19)[variant]
    phase = rng.uniform(0, 2 * np.pi)
    for leaf in range(count + 5):
        dry = leaf >= count
        layer = 1.0 if dry else leaf / (count - 1)
        angle = phase + leaf * GOLDEN_ANGLE + rng.uniform(-0.26, 0.26)
        length = rng.uniform(0.40, 0.72) * (0.55 + 0.45 * layer)
        width = rng.uniform(0.067, 0.090) * (0.79 + 0.21 * layer)
        arc = rng.uniform(0.045, 0.112)
        crooked = rng.uniform(-0.13, 0.13)
        roll = rng.uniform(-0.67, 0.67)
        tip = rng.uniform(0.64, 0.84)
        flush = tip - rng.uniform(0.065, 0.105)
        pigmented = not dry and leaf % 5 != 0
        t = np.linspace(0, 1, 21 if detailed else 6)
        if pigmented:
            t = np.unique(np.r_[t, flush, tip])
        radial = np.array((np.cos(angle), np.sin(angle)))
        lateral = np.array((-radial[1], radial[0]))
        reach = length * (0.39 + 0.58 * layer)
        xy = (0.034 + 0.025 * layer + reach * t**1.26)[:, None] * radial
        xy += (crooked * t**2)[:, None] * lateral
        rise = 0.17 * (1 - layer) + (0.026 if dry else 0.073)
        droop = (0.012 if dry else 0.085 * layer) * t**3
        z = -0.012 + rise * t + (0.036 if dry else arc) * np.sin(np.pi * t) - droop
        half = (
            0.5
            * width
            * np.interp(t, [0, 0.17, 0.7, 0.94, 1], [0.52, 1, 0.86, 0.52, 0.015])
        )
        if dry:
            half *= 0.78
        if detailed:
            teeth = (np.arange(len(t)) % 2) * np.sin(np.pi * t) ** 2
            half += 0.0018 * teeth
        centre = np.column_stack((xy, z))
        side = np.column_stack((half[:, None] * lateral, roll * t * half))
        vertices = np.stack((centre - side, centre, centre + side), axis=1)
        vertices[:, (0, 2), 2] += 0.41 * half[:, None]
        faces = 3 * np.arange(len(t) - 1)[:, None, None] + FACES
        blade = DRY if dry else YOUNG if layer < 0.36 else LEAF
        xyz = vertices.reshape(-1, 3)
        if pigmented:
            meshes.add(blade, xyz, faces[t[:-1] < flush].reshape(-1, 3))
            meshes.add(
                FLUSH, xyz, faces[(t[:-1] >= flush) & (t[:-1] < tip)].reshape(-1, 3)
            )
            meshes.add(TIP, xyz, faces[t[:-1] >= tip].reshape(-1, 3))
        else:
            meshes.add(blade, xyz, faces.reshape(-1, 3))
    geometry = {
        name: (np.asarray(points, dtype="f4"), np.asarray(faces, dtype="i4"))
        for name, (points, faces) in meshes.items()
    }
    radius = max(
        np.linalg.norm(points[:, :2], axis=1).max() for points, _ in geometry.values()
    )
    return geometry, radius
