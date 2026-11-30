"""Place kiokio on temperate North Island woodland margins near fresh water."""

import numpy as np
import shapely

from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.open_cover import NORTH_ISLAND_TEMPERATE_FORESTS
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.blechnum.novae_zelandiae import TAXON_ID, kiokio

KIOKIO = ObservedPlant(
    TAXON_ID,
    "kiokio-1",
    frozenset(),
    kiokio,
    reach=55,
    spacing=0.95,
    candidates_m2=0.32,
    patch_m=2.9,
    fine_reach=13,
    salt=0x4F67,
    scale=(0.58, 1.09),
    burial_m=0.026,
)
BOTANICAL_FALLBACK = {NORTH_ISLAND_TEMPERATE_FORESTS: "NZN"}
FRESHWATER = frozenset(("lake", "pond", "reservoir", "river", "stream"))
BANK_REACH_M = 38.0


def kiokio_batches(cover, surfaces, water, eye_xy, seed):
    plant = KIOKIO
    if plant.taxon not in cover.atlas.species.records:
        return
    halo = plant.reach + plant.spacing
    lon, lat = cover.coordinates(np.array([eye_xy - halo, eye_xy + halo]))
    bounds = (lon[0], lat[0], lon[1], lat[1])
    if not cover.atlas.contains_ecoregions(bounds, (NORTH_ISLAND_TEMPERATE_FORESTS,)):
        return
    eye = shapely.Point(eye_xy)
    banks = tuple(
        body.footprint
        for body in water
        if body.water_class in FRESHWATER
        and body.footprint.dwithin(eye, halo + BANK_REACH_M)
    )
    if not banks:
        return
    source = cover.source
    candidates = list(
        tile_sites(
            source,
            eye_xy,
            halo,
            seed ^ plant.salt,
            density=plant.candidates_m2,
            cell_size=8,
        )
    )
    if not candidates:
        return
    xy, marks = (np.concatenate(values) for values in zip(*candidates, strict=True))
    land, region = cover.land_cells(xy, include_wood=True)
    habitat = (land == 10) & (region == NORTH_ISLAND_TEMPERATE_FORESTS)
    if not habitat.any():
        return
    xy, marks = xy[habitat], marks[habitat]
    distance = shapely.distance(shapely.union_all(banks), shapely.points(xy))
    lon, lat = cover.coordinates(xy)
    native = cover.atlas.native_mask(
        lat, lon, plant.taxon, regional_fallback=BOTANICAL_FALLBACK
    )
    dampness = np.clip(1 - distance / BANK_REACH_M, 0, 1)
    patch = patch_density(source, xy, seed ^ 0x52AF, scale=plant.patch_m)
    planted = (
        native & (distance > 0.8) & (marks[:, 2] < dampness * (0.24 + 0.76 * patch))
    )
    yield from rooted_woody_batches(
        cover,
        plant,
        surfaces,
        eye_xy,
        halo,
        xy[planted],
        marks[planted],
        materials=("forest floor", "ground"),
    )
