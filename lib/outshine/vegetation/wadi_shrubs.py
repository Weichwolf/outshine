"""Low saxaul and white broom on mapped sands of the Wadi Rum habitat."""

import numpy as np
import shapely

from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.haloxylon.persicum import (
    SAXAUL_PROFILE,
    SAXAUL_TAXON,
    white_saxaul,
)
from outshine.vegetation.plants.retama.raetam import (
    RETAMA_PROFILE,
    RETAMA_TAXON,
    white_broom,
)

WADI_SHRUBS = (
    ObservedPlant(
        SAXAUL_TAXON,
        SAXAUL_PROFILE,
        frozenset(),
        white_saxaul,
        reach=143,
        spacing=2.0,
        candidates_m2=0.068,
        patch_m=3.45,
        fine_reach=25,
        salt=0xBF8C,
        scale=(0.34, 1.15),
        burial_m=0.029,
    ),
    ObservedPlant(
        RETAMA_TAXON,
        RETAMA_PROFILE,
        frozenset(),
        white_broom,
        reach=124,
        spacing=2.3,
        candidates_m2=0.028,
        patch_m=4.8,
        fine_reach=25,
        salt=0xA869,
        scale=(0.31, 0.95),
        burial_m=0.027,
    ),
)


def sand_candidates(cover, sand, plant, eye, halo, seed):
    for xy, marks in tile_sites(
        cover.source, eye, halo, seed, density=plant.candidates_m2, cell_size=8
    ):
        inside = shapely.contains_xy(sand, *xy.T)
        xy, marks = xy[inside], marks[inside]
        if not len(xy):
            continue
        lon, lat = cover.coordinates(xy)
        land, _ = cover.land_cells(xy, include_sand=True)
        native = cover.atlas.native_mask(lat, lon, plant.taxon)
        patch = patch_density(cover.source, xy, seed ^ 0x380F, scale=plant.patch_m)
        probe = np.array(((2.5, 0), (-2.5, 0), (0, 2.5), (0, -2.5)))
        east, west, north, south = (
            cover.source.height((xy[:, None] + probe).reshape(-1, 2)).reshape(-1, 4).T
        )
        slope = np.hypot(east - west, north - south) / 5
        keep = native & np.isin(land, (20, 30, 60)) & (slope < 0.38)
        keep &= marks[:, 2] < 0.055 + 0.73 * patch**2.5
        if keep.any():
            yield xy[keep], marks[keep]


def wadi_shrubs(cover, surfaces, sand, eye, seed):
    if sand is None or sand.is_empty:
        return
    occupied = shapely.union_all(
        [
            geometry
            for name, geometry in cover.overrides
            if name
            in {"bare rock", "scree", "settlement", "water", "wetland", "wood", "ice"}
        ]
    )
    habitat = sand.difference(occupied)
    for plant in WADI_SHRUBS:
        if plant.taxon not in cover.atlas.species.records:
            continue
        halo = plant.reach + plant.spacing
        if not shapely.dwithin(habitat, shapely.Point(eye), halo):
            continue
        candidates = list(
            sand_candidates(cover, habitat, plant, eye, halo, seed ^ plant.salt)
        )
        if candidates:
            xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
            yield from rooted_woody_batches(
                cover,
                plant,
                surfaces,
                eye,
                halo,
                xy,
                marks,
                habitat=habitat,
                minimum_fit=0.65,
            )
