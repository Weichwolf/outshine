"""Infer New Zealand foredune populations near mapped open sand and cover."""

from dataclasses import replace
from functools import partial

import numpy as np
import shapely

from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.ficinia import spiralis
from outshine.vegetation.plants.spinifex import sericeus

SPINIFEX = ObservedPlant(
    sericeus.TAXON_ID,
    "spinifex",
    frozenset(),
    sericeus.spinifex,
    reach=64,
    spacing=0.47,
    candidates_m2=2.2,
    patch_m=1.7,
    fine_reach=16,
    salt=0xCEA3,
    scale=(0.66, 1.18),
    burial_m=0.030,
)
PINGAO = ObservedPlant(
    spiralis.TAXON_ID,
    "pingao",
    frozenset(),
    spiralis.pingao,
    reach=66,
    spacing=0.97,
    candidates_m2=0.24,
    patch_m=2.1,
    fine_reach=16,
    salt=0x0B28,
    scale=(0.70, 1.16),
    burial_m=0.022,
)


def foredune_habitat(cover, sand, water):
    if not all(
        plant.taxon in cover.atlas.species.records for plant in (SPINIFEX, PINGAO)
    ):
        return None
    vegetation = shapely.union_all(
        [geom for name, geom in cover.overrides if name in ("grass", "meadow", "scrub")]
    )
    habitat = sand.buffer(19, quad_segs=3).intersection(
        vegetation.buffer(6, quad_segs=3)
    )
    occupied = [
        geom
        for name, geom in cover.overrides
        if name in ("wood", "water", "wetland", "settlement", "bare rock")
    ]
    occupied.extend(body.footprint.buffer(4, quad_segs=2) for body in water)
    habitat = habitat.difference(shapely.union_all(occupied))
    return None if habitat.is_empty else habitat


def dune_candidates(cover, habitat, plant, eye_xy, halo, seed):
    for xy, marks in tile_sites(
        cover.source, eye_xy, halo, seed, density=plant.candidates_m2, cell_size=4
    ):
        inside = shapely.contains_xy(habitat, *xy.T)
        if not inside.any():
            continue
        xy, marks = xy[inside], marks[inside]
        lon, lat = cover.coordinates(xy)
        native = cover.atlas.native_mask(lat, lon, plant.taxon)
        patches = patch_density(cover.source, xy, seed ^ 0x6C22, scale=plant.patch_m)
        distance = shapely.distance(shapely.points(xy), habitat.boundary)
        margin = np.clip(distance / 4.0, 0, 1)
        open_fraction = np.clip((patches - 0.29) * 1.6, 0, 0.9)
        keep = native & (marks[:, 2] < open_fraction * margin)
        if keep.any():
            yield xy[keep], marks[keep]


def foredune_batches(cover, surfaces, habitat, eye_xy, seed):
    spinifex = replace(
        SPINIFEX,
        geometry=partial(sericeus.spinifex, fruit=cover.month in sericeus.FRUIT_MONTHS),
    )
    for plant in (spinifex, PINGAO):
        halo = plant.reach + plant.spacing
        if not shapely.dwithin(habitat, shapely.Point(eye_xy), halo):
            continue
        candidates = list(
            dune_candidates(cover, habitat, plant, eye_xy, halo, seed ^ plant.salt)
        )
        if candidates:
            xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
            yield from rooted_woody_batches(
                cover,
                plant,
                surfaces,
                eye_xy,
                halo,
                xy,
                marks,
                habitat=habitat,
                materials=("ground", "grass", "meadow", "sand"),
            )
