"""Root the mapped limber-pine and bitterbrush communities on their local soil."""

import numpy as np

from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.pinus.flexilis import (
    LIMBER_PINE_PROFILE,
    LIMBER_PINE_TAXON,
    limber_pine,
)
from outshine.vegetation.plants.purshia.tridentata import (
    BITTERBRUSH_PROFILE,
    BITTERBRUSH_TAXON,
    bitterbrush,
)

SPARSE_PINE = frozenset(("CRMO-VMI:2",))
WOODLAND = frozenset(("CRMO-VMI:3", "CRMO-VMI:4"))
BITTERBRUSH_STANDS = frozenset(("CRMO-VMI:3", "CRMO-VMI:27"))
CRATERS_PLANTS = (
    ObservedPlant(
        LIMBER_PINE_TAXON, LIMBER_PINE_PROFILE, WOODLAND | SPARSE_PINE, limber_pine,
        reach=163, spacing=7.1, candidates_m2=0.0095, patch_m=7.6,
        fine_reach=19, salt=0x5C97, scale=(0.74, 1.27), burial_m=0.0,
    ),
    ObservedPlant(
        BITTERBRUSH_TAXON, BITTERBRUSH_PROFILE, BITTERBRUSH_STANDS | SPARSE_PINE,
        bitterbrush, reach=94, spacing=1.46, candidates_m2=0.235, patch_m=3.1,
        fine_reach=23, salt=0xD164, scale=(0.56, 1.29), burial_m=0.04,
    ),
)


def craters_sites(cover, plant, eye_xy, halo, seed):
    atlas = cover.atlas
    candidates = list(
        tile_sites(
            cover.source, eye_xy, halo, seed,
            density=plant.candidates_m2, cell_size=9,
        )
    )
    if not candidates:
        return np.empty((0, 2)), np.empty((0, 3))
    xy, marks = (np.concatenate(values) for values in zip(*candidates, strict=True))
    # The vegetation survey resolves vegetated gaps in the broad mapped lava field.
    cover_code, _ = cover.land_cells(xy, include_wood=True, include_rock=True)
    lon, lat = cover.coordinates(xy)
    units, _ = atlas.observed_cells(lat, lon)
    allowed = atlas.observation_mask(units, plant.units) & np.isin(cover_code, (10, 20, 30, 60))
    xy, marks, units = (part[allowed] for part in (xy, marks, units))
    if not len(xy):
        return xy, marks
    patch = patch_density(cover.source, xy, seed ^ 0xA45D, scale=plant.patch_m)
    mass = np.where(atlas.observation_mask(units, SPARSE_PINE), 0.20, 1.0)
    keep = marks[:, 2] < mass * (0.16 + 0.76 * patch**1.53)
    xy, marks = xy[keep], marks[keep]
    lon, lat = cover.coordinates(xy)
    native = atlas.native_mask(lat, lon, plant.taxon)
    return xy[native], marks[native]


def craters_woodland(cover, surfaces, eye_xy, seed):
    for plant in CRATERS_PLANTS:
        if not plant.units.intersection(cover.atlas.observation_indices):
            continue
        halo = plant.reach + plant.spacing
        lon, lat = cover.coordinates(np.array([eye_xy - halo, eye_xy + halo]))
        if not any(cover.atlas.evidence_windows((lon[0], lat[0], lon[1], lat[1]), "observed_vegetation")):
            continue
        xy, marks = craters_sites(cover, plant, eye_xy, halo, seed ^ plant.salt)
        yield from rooted_woody_batches(
            cover, plant, surfaces, eye_xy, halo, xy, marks, minimum_fit=0.63,
            overhang=True,
        )
