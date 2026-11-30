"""Place spiny tree ferns in documented Albertine Rift forest habitat."""

import numpy as np
import shapely

from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.alsophila.manniana import TAXON_ID, spiny_tree_fern

ALBERTINE_RIFT_MONTANE_FORESTS = 1
SPINY_TREE_FERN = ObservedPlant(
    TAXON_ID,
    "spiny-tree-fern-1",
    frozenset(),
    spiny_tree_fern,
    reach=75,
    spacing=2.4,
    candidates_m2=0.081,
    patch_m=3.8,
    fine_reach=13,
    salt=0xFE20,
    scale=(0.54, 1.04),
)
RIPARIAN_WIDTH_M = 27.0


def waterway_habitat(source, water, eye_xy, reach):
    bounds = shapely.Point(eye_xy).buffer(reach + RIPARIAN_WIDTH_M)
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


def afromontane_ferns(cover, surfaces, water, eye_xy, seed):
    plant = SPINY_TREE_FERN
    source = cover.source
    if plant.taxon not in cover.atlas.species.records:
        return
    halo = plant.reach + plant.spacing
    waterways = waterway_habitat(source, water, eye_xy, halo)
    if waterways.is_empty:
        return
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
    distance = shapely.distance(waterways, shapely.points(xy))
    near_bank = (distance > 0.6) & (distance < RIPARIAN_WIDTH_M)
    if not near_bank.any():
        return
    xy, marks, distance = (values[near_bank] for values in (xy, marks, distance))
    land, region = cover.land_cells(xy, include_wood=True)
    elevation = source.covered_height(xy) + source.datum
    forest = (land == 10) & (region == ALBERTINE_RIFT_MONTANE_FORESTS)
    belt = (elevation >= 1500) & (elevation <= 2500)
    moisture = np.clip(1 - distance / RIPARIAN_WIDTH_M, 0, 1)
    patch = patch_density(source, xy, seed ^ 0x83CC, scale=plant.patch_m)
    lon, lat = cover.coordinates(xy)
    native = cover.atlas.native_mask(lat, lon, plant.taxon)
    planted = forest & belt & native & (marks[:, 2] < moisture * (0.18 + 0.74 * patch))
    yield from rooted_woody_batches(
        cover, plant, surfaces, eye_xy, halo, xy[planted], marks[planted], overhang=True
    )
