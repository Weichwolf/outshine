"""World-space grass cover for continental Eurasian steppes."""

import numpy as np

from .plant_sites import patch_density

KAZAKH_STEPPE = 732
MONGOLIAN_MANCHURIAN_GRASSLAND = 734
SELENGE_ORKHON_FOREST_STEPPE = 737
STEPPE_ECOREGIONS = (
    KAZAKH_STEPPE,
    MONGOLIAN_MANCHURIAN_GRASSLAND,
    SELENGE_ORKHON_FOREST_STEPPE,
)


def grass_fraction(source, xy, land, ecoregion, seed):
    patches = patch_density(source, xy, seed ^ 0x7FC8, scale=5.0)
    clumps = patch_density(source, xy, seed ^ 0x19DE, scale=1.15)
    forest_steppe = ecoregion == SELENGE_ORKHON_FOREST_STEPPE
    grass = np.select(
        (ecoregion == KAZAKH_STEPPE, forest_steppe),
        (0.54 + 0.37 * patches + 0.08 * clumps, 0.32 + 0.27 * patches + 0.07 * clumps),
        0.44 + 0.43 * patches + 0.12 * clumps,
    )
    return np.select(
        (land == 30, land == 20, (land == 60) & ~forest_steppe),
        (
            grass,
            0.18 + 0.39 * patches + 0.14 * clumps,
            0.014 + 0.10 * clumps**2,
        ),
    )


def sward_fraction(grass, land, ecoregion):
    """Include the low graminoids and forbs underneath the taller grass clumps."""
    pasture = (land == 30) & (ecoregion == SELENGE_ORKHON_FOREST_STEPPE)
    return np.where(pasture, 0.54 + 0.58 * grass, grass)


def straw_fraction(month, ecoregion):
    if ecoregion == KAZAKH_STEPPE:
        return (0.96, 0.96, 0.92, 0.70, 0.36, 0.19, 0.26, 0.31, 0.62, 0.86, 0.94, 0.96)[
            month - 1
        ]
    return (0.90, 0.90, 0.90, 0.83, 0.49, 0.22, 0.25, 0.36, 0.58, 0.78, 0.90, 0.90)[
        month - 1
    ]


def track_pressure(source, xy, seed):
    broad = patch_density(source, xy, seed ^ 0xA61D, scale=1.75)
    local = patch_density(source, xy, seed ^ 0xC619, scale=0.56)
    return 0.78 * broad + 0.22 * local


def track_turf_blend(source, xy, seed, wear):
    """Break recovering turf into rooted patches while preserving bare tread."""
    turf = wear < 0
    if not turf.any():
        return wear
    candidates = xy[turf]
    clumps = patch_density(source, candidates, seed ^ 0xFC02, scale=0.073)
    colonies = patch_density(source, candidates, seed ^ 0x718C, scale=0.19)
    recovery = -wear[turf]
    patch = 0.28 * clumps + 0.72 * colonies
    transition = 4 * recovery * (1 - recovery)
    fraction = np.clip(recovery + 0.55 * transition * np.tanh(6 * (patch - 0.48)), 0, 1)
    blend = wear.copy()
    blend[turf] = -fraction
    return blend
