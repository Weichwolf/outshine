"""Floating water hyacinth rosettes with inflated petioles and hanging roots."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.waterline_plants import tube

TAXON_ID = "outshine:taxon:wcvp:259467"
LEAF = "water hyacinth leaf"
YOUNG_LEAF = "water hyacinth young leaf"
PETIOLE = "water hyacinth petiole"
ROOT = "water hyacinth roots"
MATERIALS = {
    LEAF: PlantMaterial((0.067, 0.153, 0.025), 0.35, transmission=0.25),
    YOUNG_LEAF: PlantMaterial((0.124, 0.234, 0.037), 0.39, transmission=0.30),
    PETIOLE: PlantMaterial((0.152, 0.243, 0.044), 0.56, transmission=0.19),
    ROOT: PlantMaterial((0.049, 0.022, 0.028), 0.79),
}


@cache
def blade(detailed):
    angle = np.linspace(0.0, 2 * np.pi, 12 if detailed else 6, endpoint=False)
    x = 0.50 * np.sin(angle) * (1 + 0.11 * np.cos(angle))
    y = 0.50 - 0.50 * np.cos(angle)
    rim = np.column_stack((x, y, 0.17 * x**2 - 0.08 * y**2))
    vertices = np.vstack(([0.0, 0.48, 0.051], rim))
    indices = np.arange(1, len(vertices))
    return vertices, np.column_stack(
        (np.zeros_like(indices), indices, np.roll(indices, -1))
    )


@cache
def rosette(variant, detailed):
    rng = np.random.default_rng(0xC251 + variant)
    above, below = MeshBuffers(), MeshBuffers()
    leaf, faces = blade(detailed)
    t = np.linspace(0.0, 1.0, 5 if detailed else 3)
    for i in range(5 + variant % 3):
        azimuth = i * 2.39996 + rng.uniform(-0.23, 0.23)
        outward = np.array([np.cos(azimuth), np.sin(azimuth), 0.0])
        across = np.array([outward[1], -outward[0], 0.0])
        petiole_height = rng.uniform(0.058, 0.23)
        reach = rng.uniform(0.035, 0.083)
        centres = t[:, None] ** 1.35 * reach * outward
        centres[:, 2] = petiole_height * t
        radii = 0.0022 + rng.uniform(0.009, 0.023) * np.sin(np.pi * t) ** 2
        tube(above, PETIOLE, centres, radii, sides=5 if detailed else 3)

        slope = rng.uniform(-0.36, 0.50)
        axis = np.cos(slope) * outward + [0.0, 0.0, np.sin(slope)]
        frame = np.stack((across, axis, np.cross(across, axis)))
        shape = leaf * [rng.uniform(0.045, 0.115), rng.uniform(0.052, 0.124), 0.10]
        above.add(
            YOUNG_LEAF if petiole_height < 0.105 else LEAF,
            shape @ frame + centres[-1],
            faces,
        )

    if detailed:
        for i in range(7):
            azimuth = i * 2.39996 + rng.uniform(-0.30, 0.30)
            radial = rng.uniform(0.018, 0.058) * np.array(
                [np.cos(azimuth), np.sin(azimuth)]
            )
            drift = (t + 0.11 * np.sin(t * 8 + i) * t)[:, None] * radial
            depth = rng.uniform(0.08, 0.30) * t
            # Order rings from tip to collar for outward tube normals.
            tube(
                below,
                ROOT,
                np.column_stack((drift, -depth))[::-1],
                0.0004 + 0.0020 * t,
                sides=3,
            )

    return tuple(
        {
            name: (np.asarray(vertices), np.asarray(indices))
            for name, (vertices, indices) in part.items()
        }
        for part in (above, below)
    )
