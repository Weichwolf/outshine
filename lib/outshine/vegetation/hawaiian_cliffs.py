"""Low vegetation of documented native wet cliff communities on Hawaiʻi."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.dicranopteris import linearis
from outshine.vegetation.plants.metrosideros import polymorpha
from outshine.vegetation.woodland_prior import atlas_cover_regions
from outshine.water.shore_grade import smoothstep

NATIVE_WET_CLIFF = "HI-CAH:NATIVE-WET-CLIFF"
HAWAII_MOIST_FORESTS = {623: "HAW"}
CAH_EDGE_UNCERTAINTY_M = 15.0
ULUHE = ObservedPlant(
    linearis.TAXON_ID, "uluhe-mat-1", frozenset((NATIVE_WET_CLIFF,)), linearis.uluhe,
    reach=78, spacing=0.78, candidates_m2=1.8, patch_m=4.2, fine_reach=10,
    salt=0xD7BD, scale=(0.86, 1.38), burial_m=0.018,
)
OHIA = ObservedPlant(
    polymorpha.TAXON_ID, "ohia-ridge-shrub-1", frozenset((NATIVE_WET_CLIFF,)),
    polymorpha.ridge_shrub, reach=75, spacing=1.33, candidates_m2=1.44,
    patch_m=7.2, fine_reach=13, salt=0x6C02, scale=(0.85, 1.50),
)


def cliff_shrubland(atlas, source, reach):
    if NATIVE_WET_CLIFF not in atlas.observation_indices:
        return None

    def wet_cliff(latitude, longitude):
        indices, _ = atlas.observed_cells(latitude, longitude)
        return atlas.observation_mask(indices, ULUHE.units)

    return atlas_cover_regions(atlas, source, reach, "observed_vegetation", wet_cliff)


def cliff_plants(cover, surfaces, eye_xy, seed):
    yield from cliff_plant_batches(ULUHE, cover, surfaces, eye_xy, seed, (10, 20, 30, 60))
    yield from cliff_plant_batches(OHIA, cover, surfaces, eye_xy, seed, (10, 20, 30))


def cliff_plant_batches(plant, cover, surfaces, eye_xy, seed, mapped_land):
    atlas = cover.atlas
    if plant.taxon not in atlas.species.records or NATIVE_WET_CLIFF not in atlas.observation_indices:
        return
    source = cover.source
    halo = plant.reach + 2 * plant.spacing
    reach = halo + CAH_EDGE_UNCERTAINTY_M
    lon, lat = cover.coordinates(np.array([eye_xy - reach, eye_xy + reach]))
    if not atlas.contains_observations((lon[0], lat[0], lon[1], lat[1]), plant.units):
        return
    shrubland = cliff_shrubland(atlas, source, reach + np.linalg.norm(eye_xy))
    if shrubland.is_empty:
        return
    sites = list(tile_sites(
        source, eye_xy, halo, seed ^ plant.salt,
        density=plant.candidates_m2, cell_size=6,
    ))
    if not sites:
        return
    xy, marks = (np.concatenate(parts) for parts in zip(*sites, strict=True))
    distance = shapely.distance(shapely.points(xy), shrubland)
    nearby = distance < CAH_EDGE_UNCERTAINTY_M
    if not nearby.any():
        return
    xy, marks, distance = (rows[nearby] for rows in (xy, marks, distance))
    lon, lat = cover.coordinates(xy)
    land, _ = atlas.land_cells(lat, lon)
    elevation = source.covered_height(xy) + source.datum
    patches = patch_density(source, xy, seed ^ 0x230C, scale=plant.patch_m)
    known = (distance == 0) & np.isin(land, mapped_land)
    selected = (known | np.isin(land, (20, 30))) & (elevation >= 0) & (elevation <= 2000)
    selected &= atlas.native_mask(
        lat, lon, plant.taxon, regional_fallback=HAWAII_MOIST_FORESTS,
    )
    evidence = smoothstep(1 - distance / CAH_EDGE_UNCERTAINTY_M)
    selected &= marks[:, 2] < evidence * (0.24 + 0.71 * patches**1.25)
    yield from rooted_woody_batches(
        cover, plant, surfaces, eye_xy, halo, xy[selected], marks[selected],
        materials=(*SOIL_MATERIALS, "scrub"),
    )
