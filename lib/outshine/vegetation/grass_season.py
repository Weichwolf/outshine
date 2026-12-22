"""Climatological curing and patch cover for open grass on mapped supports."""

from datetime import date

import numpy as np

from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

TEMPERATE_GRASSLAND_BIOME = 8
NORTHERN_SHORTGRASS_PRAIRIE = 396
EASTERN_JAVA_BALI_RAIN_FORESTS = 230
STRAW_BLADES = "steppe straw blades"


def calendar_day(month, day):
    return date(2001, month, 1).timetuple().tm_yday + day - 1


def seasonal_straw(latitude, time, habitat):
    """Return the inferred standing dry fraction for a supported grass climate."""
    if habitat is None:
        return None
    day = calendar_day(time.month, time.day)
    if habitat.ecoregion_id == NORTHERN_SHORTGRASS_PRAIRIE:
        # Grasslands National Park phenology, doi:10.3390/rs4010120.
        spring, summer, cure, dormant = ((4, 16), (6, 11), (7, 17), (10, 6))
    elif habitat.ecoregion_id == EASTERN_JAVA_BALI_RAIN_FORESTS:
        # Bekol wet season from November to April, doi:10.3759/tropics.20.45.
        spring, summer, cure, dormant = ((11, 5), (12, 31), (4, 23), (6, 19))
    elif habitat.biome_id == TEMPERATE_GRASSLAND_BIOME and abs(latitude) >= 30:
        spring, summer, cure, dormant = ((4, 12), (6, 19), (8, 1), (10, 25))
        day -= 182 if latitude < 0 else 0
    else:
        return None
    spring, summer, cure, dormant = (
        calendar_day(*pair) for pair in (spring, summer, cure, dormant)
    )
    cure = spring + (cure - spring) % 365
    dormant = spring + (dormant - spring) % 365
    phase = spring + (day - spring) % 365
    growth = smoothstep(np.clip((phase - spring) / (summer - spring), 0, 1))
    growth *= 1 - smoothstep(np.clip((phase - cure) / (dormant - cure), 0, 1))
    return 0.94 - 0.76 * growth


def sward_fields(source, xy, seed, straw):
    """Sample the same inferred grass cover and dry fraction at every scale."""
    fine = patch_density(source, xy, seed ^ 0x3E79, scale=0.92)
    stand = patch_density(source, xy, seed ^ 0x94AF, scale=4.5)
    return sward_response(fine, stand, straw)


def sward_response(fine, stand, straw):
    patch = 0.35 * fine + 0.65 * stand
    # Low-density openings cure earlier than sheltered, denser patches.
    density = smoothstep(patch)
    cover = 0.24 + 0.70 * density
    # Stands diverge most during curing. Limit the shift by the remaining
    # green and dry fractions so a fully cured stand stays dry.
    shift = (1 - 2 * density) * straw * (1 - straw)
    # Preserve the basal blade area in sparse openings.
    dry = straw + np.minimum(shift, 0.31 * np.maximum(0.5 - patch, 0))
    return cover, dry


def dry_herb_fields(source, xy, seed, straw):
    """Sparse herb patches, their dry grass fraction and their broadleaf share."""
    stand = patch_density(source, xy, seed ^ 0x8AE9, scale=2.4)
    clumps = patch_density(source, xy, seed ^ 0x4F6A, scale=0.48)
    mixture = 0.64 * stand + 0.36 * clumps
    patch = smoothstep(np.clip((mixture - 0.43) / 0.29, 0, 1))
    density = 0.02 + 0.98 * patch
    dry = np.clip(straw + 0.29 * (1 - patch), 0, 1)
    return density, dry, 0.22 + 0.27 * patch
