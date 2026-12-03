"""Short rhizome-linked shoots with stiff, keeled and tapering leaves."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.waterline_plants import tube

TAXON_ID = "outshine:taxon:wcvp:237937"
PROFILE = "cyperus-pedunculatus-1"
LEAF = "cyperus pedunculatus blade"
YOUNG = "cyperus pedunculatus inner blade"
HEAD = "cyperus pedunculatus spikelet"
SHEATH = "cyperus pedunculatus sheath"
MATERIALS = {
    LEAF: PlantMaterial((0.124, 0.177, 0.032), 0.61, transmission=0.20, smooth=True),
    YOUNG: PlantMaterial((0.153, 0.204, 0.050), 0.59, transmission=0.17, smooth=True),
    HEAD: PlantMaterial((0.148, 0.090, 0.032), 0.86),
    SHEATH: PlantMaterial((0.201, 0.134, 0.052), 0.84),
}


def blade(meshes, root, angle, length, width, spread, detailed, material):
    t = np.linspace(0, 1, 6 if detailed else 3)
    out = np.array([np.cos(angle), np.sin(angle), 0])
    side = np.array([-out[1], out[0], 0])
    reach = length * spread * t**1.18
    rise = length * (np.sqrt(1 - spread**2) * t - 0.18 * spread * t**3)
    mid = root + reach[:, None] * out + rise[:, None] * (0, 0, 1)
    half = (0.006 + 0.994 * np.maximum(1 - t, 0) ** 0.79) * (
        0.55 + 0.45 * np.sin(t * np.pi)
    )
    lip = width * half
    ridge = mid + (0.26 * lip)[:, None] * np.cross(side, out + (0, 0, 1))
    vertices = np.stack(
        (mid - lip[:, None] * side, ridge, mid + lip[:, None] * side), axis=1
    )
    segment = np.arange(len(t) - 1)[:, None] * 3
    faces = segment + [0, 1, 3, 1, 4, 3, 1, 2, 4, 2, 5, 4]
    meshes.add(material, vertices.reshape(-1, 3), faces.reshape(-1, 3))


@cache
def shoots(variant, detailed):
    rng = np.random.default_rng(237937 + variant)
    meshes = MeshBuffers()
    number = 1 + variant % 3
    for shoot in range(number):
        root = np.r_[rng.uniform(-0.077, 0.077, 2), 0] if shoot else np.zeros(3)
        height = rng.uniform(0.058, 0.126)
        tube(
            meshes,
            SHEATH,
            root + np.array(((0, 0, 0), (0, 0, height * 0.35))),
            np.array((0.0035, 0.0023)),
            sides=4,
        )
        bearing = rng.uniform(0, 2 * np.pi)
        for leaf in range(9):
            bearing += 2.36 + rng.uniform(-0.41, 0.41)
            base = root + (0, 0, height * min(0.50, 0.057 * leaf))
            length = height * rng.uniform(0.8, 1.27)
            width = rng.uniform(0.0023, 0.0033)
            spread = rng.uniform(0.30, 0.82)
            if detailed or leaf < 3 or leaf % 2 == 0:
                blade(
                    meshes,
                    base,
                    bearing,
                    length,
                    width,
                    spread,
                    detailed,
                    LEAF if leaf < 5 else YOUNG,
                )
        if variant % 3 == 0:
            top = root + (0, 0, 0.81 * height)
            tube(
                meshes,
                YOUNG,
                np.vstack((root, top)),
                np.array((0.0017, 0.0011)),
                sides=3,
            )
            for angle in (0, 2.1, 4.2):
                offset = np.array((0.003 * np.cos(angle), 0.003 * np.sin(angle), 0))
                stem = (
                    top + offset + np.array(((0, 0, 0), (0, 0, 0.007), (0, 0, 0.013)))
                )
                tube(meshes, HEAD, stem, np.array((0.0013, 0.0026, 0.0006)), sides=4)
    return meshes
