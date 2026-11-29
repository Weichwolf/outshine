"""World-space grass cover for the Mongolian-Manchurian grassland."""

import numpy as np

from .plant_sites import patch_density


def grass_fraction(source, xy, land, seed):
    patches = patch_density(source, xy, seed ^ 0x7FC8, scale=5.0)
    clumps = patch_density(source, xy, seed ^ 0x19DE, scale=1.15)
    return np.select(
        (land == 30, land == 20, land == 60),
        (
            0.44 + 0.43 * patches + 0.12 * clumps,
            0.18 + 0.39 * patches + 0.14 * clumps,
            0.014 + 0.10 * clumps**2,
        ),
    )


def straw_fraction(time):
    return (0.90, 0.90, 0.90, 0.83, 0.49, 0.22, 0.25, 0.36, 0.58, 0.78, 0.90, 0.90)[
        time.month - 1
    ]


def track_pressure(source, xy, seed):
    broad = patch_density(source, xy, seed ^ 0xA61D, scale=1.75)
    local = patch_density(source, xy, seed ^ 0xC619, scale=0.56)
    return 0.78 * broad + 0.22 * local
