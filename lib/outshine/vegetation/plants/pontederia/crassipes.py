"""Floating water hyacinth rosettes with inflated petioles and hanging roots."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.waterline_plants import tube

TAXON_ID = "outshine:taxon:wcvp:259467"
LEAF = "water hyacinth leaf"
YOUNG_LEAF = "water hyacinth young leaf"
PETIOLE = "water hyacinth petiole"
ROOT = "water hyacinth roots"
MATERIALS = {
    LEAF: PlantMaterial((0.059, 0.149, 0.025), 0.39, transmission=0.25, smooth=True),
    YOUNG_LEAF: PlantMaterial(
        (0.108, 0.215, 0.038), 0.42, transmission=0.30, smooth=True
    ),
    PETIOLE: PlantMaterial((0.133, 0.211, 0.041), 0.54, transmission=0.19, smooth=True),
    ROOT: PlantMaterial((0.049, 0.022, 0.028), 0.79),
}


@cache
def blade(detailed, crowded):
    mesh = Blade(
        length=1,
        width=1,
        widest=0.47 if crowded else 0.42,
        base_fill=0.11,
        lobes=0,
        bend=-0.33,
        fold=0.22,
        twist=0.10,
        petiole=0,
    ).mesh(6 if detailed else 3)
    return mesh["vertices"], mesh["faces"]


@cache
def rosette(variant, detailed, crowded):
    rng = np.random.default_rng(0xC251 + variant)
    above, below = MeshBuffers(), MeshBuffers()
    leaf, faces = blade(detailed, crowded)
    t = np.array(
        [0.0, 0.17, 0.37, 0.66, 1.0]
        if detailed
        else ([0.0, 1.0] if crowded else [0.0, 0.35, 1.0])
    )
    if crowded:
        height_range, reach_range = (0.115, 0.236), (0.022, 0.054)
        bulb_range = (0.0005, 0.0020)
        width_range, length_range = (0.077, 0.112), (0.091, 0.125)
    else:
        height_range, reach_range = (0.065, 0.111), (0.038, 0.077)
        bulb_range = (0.008, 0.016)
        width_range, length_range = (0.053, 0.090), (0.065, 0.104)
    count = 5 + variant % 3
    for i in range(count):
        azimuth = i * 2.39996 + rng.uniform(-0.23, 0.23)
        outward = np.array([np.cos(azimuth), np.sin(azimuth), 0.0])
        across = np.array([outward[1], -outward[0], 0.0])
        # Outer leaves spread. Inner leaves rise through the older canopy.
        age = 1 - i / (count - 1)
        petiole_height = rng.uniform(*height_range)
        petiole_height *= 1.12 - 0.31 * age
        reach = rng.uniform(*reach_range)
        reach *= 0.65 + 0.35 * age
        centres = t[:, None] ** 1.3 * reach * outward
        centres[:, 2] = petiole_height * t
        bulb = rng.uniform(*bulb_range)
        radii = 0.0029 - 0.0012 * t + bulb * 3 * (np.sin(np.pi * t) * (1 - t)) ** 2
        tube(above, PETIOLE, centres, radii, sides=6 if detailed else 3)

        slope = rng.uniform(0.03, 0.43) + 0.48 * (1 - age)
        axis = np.cos(slope) * outward + [0.0, 0.0, np.sin(slope)]
        frame = np.stack((across, axis, np.cross(across, axis)))
        width = rng.uniform(*width_range)
        length = rng.uniform(*length_range)
        shape = leaf * [width, length, length]
        above.add(
            YOUNG_LEAF if age < 0.29 else LEAF,
            shape @ frame + centres[-1],
            faces,
        )

    if detailed:
        t = np.linspace(0.0, 1.0, 5)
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
