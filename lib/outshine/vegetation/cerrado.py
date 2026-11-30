"""Seasonal ground cover for open Cerrado and Chiquitano savanna."""

from calendar import monthrange

import numpy as np

from outshine.vegetation.plant_sites import patch_density

CHIQUITANO_DRY_FORESTS = 529
CERRADO = 567
OPEN_SAVANNA_REGIONS = (CHIQUITANO_DRY_FORESTS, CERRADO)
GREEN_BLADES = "grass blades"
DRY_BLADES = "savanna straw blades"


def open_savanna(land, regions):
    return np.isin(land, (20, 30, 90)) & np.isin(regions, OPEN_SAVANNA_REGIONS)


def straw_fraction(time):
    month = time.month + (time.day - 1) / monthrange(time.year, time.month)[1]
    return float(
        np.interp(
            month,
            (1, 3, 5, 7, 9, 10, 11, 12, 13),
            (0.12, 0.18, 0.39, 0.68, 0.83, 0.72, 0.40, 0.17, 0.12),
        )
    )


def grass_patch(source, xy, seed):
    stands = patch_density(source, xy, seed ^ 0x558C, scale=2.7)
    gaps = patch_density(source, xy, seed ^ 0x3E11, scale=0.48)
    return 0.73 * stands + 0.27 * gaps


def grass_fraction(land, patch):
    return np.where(land == 20, 0.16 + 0.60 * patch**1.5, 0.51 + 0.45 * patch)


def sward_fraction(source, xy, land, patch, seed):
    colonies = patch_density(source, xy, seed ^ 0xC961, scale=0.12)
    carpet = np.clip((colonies - 0.17) / 0.63, 0, 1)
    carpet = carpet**2 * (3 - 2 * carpet)
    habitat_density = np.where(land == 90, 1.0, 0.84)
    return grass_fraction(land, patch) * habitat_density * (0.30 + 0.70 * carpet)


def sward_straw(straw, land):
    return straw * np.where(land == 90, 0.76, 0.92)
