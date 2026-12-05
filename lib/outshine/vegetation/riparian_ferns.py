"""Establish native tree ferns in wet forest along fitted watercourses."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.alsophila import manniana
from outshine.vegetation.plants.dicksonia import antarctica

ALBERTINE_RIFT_MONTANE_FORESTS = 1
SPINY_TREE_FERN = ObservedPlant(
    manniana.TAXON_ID,
    "spiny-tree-fern-1",
    frozenset(),
    manniana.spiny_tree_fern,
    reach=75,
    spacing=2.4,
    candidates_m2=0.081,
    patch_m=3.8,
    fine_reach=13,
    salt=0xFE20,
    scale=(0.54, 1.04),
)
# RESOLVE temperate forest and rainforest ecoregions within the native range.
AUSTRALIAN_WET_FORESTS = (168, 176, 177, 178, 179)
SOFT_TREE_FERN = ObservedPlant(
    antarctica.TAXON_ID,
    "soft-tree-fern-1",
    frozenset(),
    antarctica.soft_tree_fern,
    reach=78,
    spacing=1.90,
    candidates_m2=0.235,
    patch_m=4.4,
    fine_reach=11.5,
    salt=0xD1C6,
    scale=(0.67, 1.16),
)
FERN_COVER_REACH_M = 216.0


def waterway_habitat(source, water, eye_xy, reach):
    bounds = shapely.Point(eye_xy).buffer(reach)
    delineated = [
        body
        for body in water
        if body.water_class == "river" and body.footprint.intersects(bounds)
    ]
    ids = {body.source_id for body in delineated if body.source_id}
    # Centerlines constrain riparian cover when the source omits the water polygon.
    centerline_banks = (
        line.intersection(bounds).buffer(2.5)
        for layer, line, tags in source.features
        if layer == "waterway"
        and tags.get("class") in ("stream", "river")
        and tags.get("intermittent", 0) == 0
        and str(tags.get("id", "")) not in ids
        and line.intersects(bounds)
    )
    return shapely.union_all(
        [
            *(body.footprint.intersection(bounds) for body in delineated),
            *centerline_banks,
        ]
    )


def riparian_fern_stands(cover, surfaces, water, eye_xy, seed):
    if cover is None:
        return
    for plant, material, regions, elevations, width in (
        (SPINY_TREE_FERN, manniana.PINNULES, (ALBERTINE_RIFT_MONTANE_FORESTS,), (1500, 2500), 27.0),
        (SOFT_TREE_FERN, antarctica.PINNULES, AUSTRALIAN_WET_FORESTS, (0, 1000), 45.0),
    ):
        batches = tuple(fern_batches(
            cover, surfaces, water, eye_xy, seed,
            replace(plant, reach=FERN_COVER_REACH_M), regions, elevations, width,
        ))
        if batches:
            yield plant, material, batches


def fern_batches(cover, surfaces, water, eye_xy, seed, plant, regions, elevations, width):
    source = cover.source
    if plant.taxon not in cover.atlas.species.records:
        return
    halo = plant.reach + plant.spacing
    aoi = halo + width
    lon, lat = cover.coordinates(np.array([eye_xy - aoi, eye_xy + aoi]))
    if not cover.atlas.contains_ecoregions((lon[0], lat[0], lon[1], lat[1]), regions):
        return
    waterways = waterway_habitat(source, water, eye_xy, aoi)
    if waterways.is_empty:
        return
    corridor = waterways.buffer(width)
    candidates = list(
        tile_sites(
            source,
            eye_xy,
            halo,
            seed ^ plant.salt,
            density=plant.candidates_m2,
            cell_size=8,
            footprint=corridor,
        )
    )
    if not candidates:
        return
    xy, marks = (np.concatenate(values) for values in zip(*candidates, strict=True))
    distance = shapely.distance(waterways, shapely.points(xy))
    near_bank = (distance > 0.6) & (distance < width)
    if not near_bank.any():
        return
    xy, marks, distance = (values[near_bank] for values in (xy, marks, distance))
    land, region = cover.land_cells(xy, include_wood=True)
    elevation = source.covered_height(xy) + source.datum
    forest = (land == 10) & np.isin(region, regions)
    belt = (elevation >= elevations[0]) & (elevation <= elevations[1])
    moisture = np.clip(1 - distance / width, 0, 1)
    patch = patch_density(source, xy, seed ^ 0x83CC, scale=plant.patch_m)
    lon, lat = cover.coordinates(xy)
    native = cover.atlas.native_mask(lat, lon, plant.taxon)
    planted = forest & belt & native & (marks[:, 2] < moisture * (0.18 + 0.74 * patch))
    yield from rooted_woody_batches(
        cover, plant, surfaces, eye_xy, halo, xy[planted], marks[planted],
        habitat=corridor, overhang=True,
    )
