"""Fit native sword fern colonies to wooded Pacific-coast terrain."""

from functools import partial

import numpy as np
import shapely

from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.polystichum import munitum

# Ecoregions 2017 Pacific-coast forests from northern California to Alaska.
COASTAL_FORESTS = (351, 357, 359, 360, 364, 365)
SWORD_FERN = ObservedPlant(
    munitum.TAXON_ID,
    munitum.PROFILE,
    frozenset(),
    munitum.geometry,
    reach=61,
    spacing=0.53,
    candidates_m2=2.5,
    patch_m=1.8,
    fine_reach=7.5,
    salt=0xCEA8,
    scale=(0.62, 1.24),
    burial_m=0.022,
)


def fern_mask(cover, xy, *, redwood):
    old_growth = redwood(xy) if redwood is not None else np.zeros(len(xy), dtype=bool)
    if munitum.TAXON_ID not in cover.atlas.species.records:
        return old_growth
    land, regions = cover.land_cells(xy, include_wood=True)
    lon, lat = cover.coordinates(xy)
    native = cover.atlas.native_mask(lat, lon, munitum.TAXON_ID)
    return native & (old_growth | ((land == 10) & np.isin(regions, COASTAL_FORESTS)))


def sword_fern_habitat(cover, eye_xy, redwood):
    if cover is None:
        return None
    if redwood is None:
        if munitum.TAXON_ID not in cover.atlas.species.records:
            return None
        lon, lat = cover.coordinates(
            np.array([eye_xy - SWORD_FERN.reach, eye_xy + SWORD_FERN.reach])
        )
        if not cover.atlas.contains_ecoregions(
            (lon[0], lat[0], lon[1], lat[1]), COASTAL_FORESTS
        ):
            return None
    return partial(fern_mask, cover, redwood=redwood)


def sword_fern_batches(cover, surfaces, habitat, eye_xy, seed, evidence, *, floor_weight=None):
    if habitat is None or habitat.is_empty:
        return
    fern = SWORD_FERN
    halo = fern.reach + fern.spacing
    sites = list(
        tile_sites(
            cover.source,
            eye_xy,
            halo,
            seed ^ fern.salt,
            density=fern.candidates_m2,
            cell_size=5,
            footprint=habitat,
        )
    )
    if not sites:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    eligible = shapely.contains_xy(habitat, *xy.T) & evidence(xy)
    xy, marks = xy[eligible], marks[eligible]
    distance = np.linalg.norm(xy - eye_xy, axis=1)
    patch = patch_density(cover.source, xy, seed ^ 0x77AF, scale=fern.patch_m)
    density = (0.15 + 0.74 * patch**1.25) * np.clip((fern.reach - distance) / 20, 0, 1)
    if floor_weight is not None:
        density *= floor_weight(xy)
    planted = marks[:, 2] < density
    yield from rooted_woody_batches(
        cover,
        fern,
        surfaces,
        eye_xy,
        halo,
        xy[planted],
        marks[planted],
        habitat=habitat,
        minimum_fit=0.63,
        materials=("forest floor",),
    )
