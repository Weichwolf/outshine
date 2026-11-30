"""Scattered woody cover in the open Cerrado and Chiquitano mosaics."""

import numpy as np

from outshine.vegetation.cerrado import OPEN_SAVANNA_REGIONS, open_savanna
from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.curatella import americana
from outshine.vegetation.plants.davilla import elliptica

PLANTS = (
    ObservedPlant(
        americana.TAXON_ID,
        americana.PROFILE_ID,
        frozenset(),
        americana.curatella,
        reach=167.0,
        spacing=5.8,
        candidates_m2=0.030,
        patch_m=9.0,
        fine_reach=25.0,
        salt=0x98D2,
        scale=(0.70, 1.27),
        burial_m=0.04,
    ),
    ObservedPlant(
        elliptica.TAXON_ID,
        elliptica.PROFILE_ID,
        frozenset(),
        elliptica.davilla,
        reach=99.0,
        spacing=1.85,
        candidates_m2=0.145,
        patch_m=4.1,
        fine_reach=19.0,
        salt=0x3C67,
        scale=(0.63, 1.26),
        burial_m=0.025,
    ),
)


def cerrado_woody(cover, surfaces, eye_xy, seed):
    atlas = cover.atlas
    plants = tuple(plant for plant in PLANTS if plant.taxon in atlas.species.records)
    if not plants:
        return
    extent = max(plant.reach + plant.spacing for plant in plants)
    lon, lat = cover.coordinates(np.array([eye_xy - extent, eye_xy + extent]))
    if not atlas.contains_ecoregions(
        (lon[0], lat[0], lon[1], lat[1]), OPEN_SAVANNA_REGIONS
    ):
        return
    for plant in plants:
        halo = plant.reach + plant.spacing
        salt = seed ^ plant.salt
        batches = list(
            tile_sites(
                cover.source,
                eye_xy,
                halo,
                salt,
                density=plant.candidates_m2,
                cell_size=10,
            )
        )
        if not batches:
            continue
        xy, marks = (np.concatenate(rows) for rows in zip(*batches, strict=True))
        land, regions = cover.land_cells(xy)
        open_land = open_savanna(land, regions)
        xy, marks, land = (rows[open_land] for rows in (xy, marks, land))
        if not len(xy):
            continue
        patch = patch_density(cover.source, xy, salt ^ 0xA7F0, scale=plant.patch_m)
        density = np.select(
            (land == 20, land == 90),
            (0.08 + 0.82 * patch**1.6, 0.024 + 0.72 * patch**3),
            default=0.045 + 0.63 * patch**1.8,
        )
        lon, lat = cover.coordinates(xy)
        active = (marks[:, 2] < density) & atlas.native_mask(lat, lon, plant.taxon)
        yield from rooted_woody_batches(
            cover,
            plant,
            surfaces,
            eye_xy,
            halo,
            xy[active],
            marks[active],
            minimum_fit=0.83,
        )
