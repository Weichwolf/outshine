"""Hanging, narrowly divided fronds of the Chilean epiphytic filmy fern."""

from functools import cache

import numpy as np

from outshine.vegetation.blade_surface import Blade
from outshine.world.mesh import Meshes

TAXON_ID = "outshine:taxon:wcvp:3143287"
LAMINA = "Hymenophyllum umbratile frond"
VARIANTS = 8
VALDIVIAN_TEMPERATE_FORESTS = 563


def habitat(cover, position, elevation):
    if not 25 <= elevation <= 940 or TAXON_ID not in cover.atlas.species.records:
        return False
    xy = position[None, :]
    land, province = cover.land_cells(xy, include_wood=True)
    if land[0] != 10 or province[0] != VALDIVIAN_TEMPERATE_FORESTS:
        return False
    lon, lat = cover.coordinates(xy)
    return bool(cover.atlas.native_mask(lat, lon, TAXON_ID)[0])


@cache
def frond(variant):
    """Open lamina with a narrow winged rachis and lobed, forward pinnae."""
    rng = np.random.default_rng(0xF120 + variant)
    petiole = rng.uniform(0.015, 0.025)
    length = rng.uniform(0.040, 0.090)
    width = rng.uniform(0.010, 0.025)
    mesh = Meshes()
    stem = Blade(
        length=length,
        width=0.0011,
        base_fill=0.64,
        lobes=0,
        bend=0,
        fold=0,
        twist=0,
        petiole=petiole,
    ).mesh(7)
    mesh.add(LAMINA, stem["vertices"], stem["faces"])
    for fraction in np.linspace(0.11, 0.92, rng.integers(6, 9)):
        profile = np.sin(np.pi * fraction) ** 0.56
        for side in (-1, 1):
            tilt = side * rng.uniform(0.83, 1.14)
            sin, cos = np.sin(tilt), np.cos(tilt)
            pinna_length = 0.56 * width * profile * rng.uniform(0.86, 1.10)
            pinna = Blade(
                length=pinna_length,
                width=0.24 * width * (0.56 + 0.44 * profile),
                widest=0.48,
                lobes=0,
                base_fill=0.23,
                bend=0.13,
                fold=0.09,
                twist=0.14,
                petiole=0,
            ).mesh(6)
            frame = np.array([[cos, -sin, 0], [sin, cos, 0], [0, 0, 1]])
            points = pinna["vertices"]
            # The pinnae divide chiefly toward the frond tip.
            lobes = 0.33 + 0.67 * np.cos(3 * np.pi * points[:, 1] / pinna_length) ** 2
            points[:, 0] *= np.where(side * points[:, 0] < 0, 1.28 * lobes, 0.53)
            points = points @ frame + [0, length * fraction, 0]
            mesh.add(LAMINA, points, pinna["faces"])
    vertices, faces = mesh[LAMINA]
    vertices = np.asarray(vertices) + [0, petiole, 0]
    return vertices, np.asarray(faces, dtype="i4")
