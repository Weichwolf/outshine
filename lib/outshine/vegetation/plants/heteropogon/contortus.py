"""Heteropogon contortus tufts, erect racemes and twisted retained awns."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.graminoid import graminoid_tuft_mesh
from outshine.vegetation.waterline_plants import tube

TAXON_ID = "outshine:taxon:wcvp:418712"
PROFILE = "heteropogon-contortus-1"
GREEN = "heteropogon contortus blades"
STRAW = "heteropogon contortus cured blades"
AWNS = "heteropogon contortus awned racemes"
MATERIALS = {
    GREEN: PlantMaterial((0.139, 0.194, 0.061), 0.82, transmission=0.26),
    STRAW: PlantMaterial((0.392, 0.273, 0.111), 0.89, transmission=0.23),
    AWNS: PlantMaterial((0.107, 0.068, 0.032), 0.92, transmission=0.08),
}


@cache
def crown(variant, detailed, cured):
    seed = 418712 + variant
    mesh = graminoid_tuft_mesh(
        seed,
        24 if detailed else 10,
        5 if detailed else 3,
        length_m=(0.17, 0.37),
        width_m=(0.0034, 0.0065) if detailed else (0.005, 0.009),
        lean_rad=(0.10, 0.58),
        bend_rad=(0.51, 1.51),
    )
    leaves = STRAW if cured else GREEN
    result = MeshBuffers()
    result.add(leaves, mesh["vertices"], mesh["faces"])
    rng = np.random.default_rng(seed ^ 0xD0C7)
    for _ in range(int(rng.integers(3, 6)) if detailed else 2):
        angle = rng.uniform(0, 2 * np.pi)
        along = np.array([np.cos(angle), np.sin(angle), 0.0])
        reach = rng.uniform(0.048, 0.155)
        height = rng.uniform(0.39, 0.62)
        t = np.linspace(0.0, 1.0, 5 if detailed else 3)
        centre = along * (0.022 + reach * t**1.7)[:, None]
        centre[:, 2] = height * t - 0.008
        tube(result, leaves, centre, 0.00155 - 0.00068 * t, sides=4)
        raceme_axis = 0.26 * along + [0.0, 0.0, 0.96]
        axis = (
            centre[-1]
            + rng.uniform(0.036, 0.069)
            * np.array([0.0, 0.48, 1.0])[:, None]
            * raceme_axis
        )
        tube(result, AWNS, axis, np.array([0.0029, 0.0021, 0.0011]), sides=4)
        if detailed and cured:
            side = np.array((-along[1], along[0], 0.0))
            turn = np.linspace(0, 1, 10)
            for rim in axis[1:]:
                curve = rim + 0.022 * turn[:, None] * along
                curve += (0.006 * (1 - turn) * np.sin(10 * turn))[:, None] * side
                curve[:, 2] += 0.058 * turn - 0.021 * turn**2
                tube(result, AWNS, curve, 0.00073 - 0.00053 * turn, sides=3)
    return {
        name: (np.asarray(points), np.asarray(faces))
        for name, (points, faces) in result.items()
    }
