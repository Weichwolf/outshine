"""Seeded Arizona Upland xeric scrub and emergent columnar cacti."""

from dataclasses import dataclass
from functools import cache

import numpy as np

from outshine.vegetation.open_cover import (
    OPEN_SURFACES,
    SONORAN_DESERT,
    rooted_open_sites,
)
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.ambrosia import deltoidea
from outshine.vegetation.plants.carnegiea.gigantea import (
    SAGUARO,
    SAGUARO_TAXON,
    SKIN,
    VARIANTS,
    saguaro,
)
from outshine.vegetation.plants.parkinsonia import microphylla
from outshine.vegetation.woodland_sites import spaced_sites

BURSAGE = deltoidea.PROFILE
PALOVERDE = microphylla.PROFILE
SONORAN_SOIL = "sonoran gravelly soil"
SONORAN_PATH = "sonoran footpath"


@dataclass(frozen=True)
class Population:
    name: str
    taxon: str
    reach_m: float
    spacing_m: float
    density_m2: float
    patch_m: float
    salt: int


POPULATIONS = (
    Population(SAGUARO, SAGUARO_TAXON, 239, 3.4, 0.027, 11.8, 0x187F),
    Population(PALOVERDE, microphylla.TAXON_ID, 220, 4.8, 0.0128, 9.2, 0x45CA),
    Population(BURSAGE, deltoidea.TAXON_ID, 148, 0.82, 0.28, 4.4, 0x7357),
)


def sonoran_candidates(cover, plant, eye, seed):
    source = cover.source
    halo = plant.reach_m + plant.spacing_m
    tiles = list(
        tile_sites(
            source, eye, halo, seed ^ plant.salt, density=plant.density_m2, cell_size=10
        )
    )
    if not tiles:
        return np.empty((0, 2)), np.empty((0, 3))
    xy, marks = (np.concatenate(values) for values in zip(*tiles, strict=True))
    land, region = cover.land_cells(xy)
    eligible = (region == SONORAN_DESERT) & np.isin(land, (20, 30, 60))
    xy, marks, land = (values[eligible] for values in (xy, marks, land))
    if not len(xy):
        return xy, marks
    patch = patch_density(source, xy, seed ^ 0xAF2B, scale=plant.patch_m)
    offsets = np.array(((0, 0), (3, 0), (-3, 0), (0, 3), (0, -3)))
    elevation, east, west, north, south = (
        source.height((xy[:, None, :] + offsets).reshape(-1, 2))
        .reshape(-1, len(offsets))
        .T
    )
    elevation += source.datum
    slope = np.hypot(east - west, north - south) / 6
    low = 160 if plant.name == SAGUARO else 350
    upland = np.clip((elevation - low) / 380, 0, 1) * np.clip(
        (1570 - elevation) / 340, 0, 1
    )
    probability = (0.29 + 0.70 * patch**1.3) * upland * np.where(land == 60, 0.49, 1.0)
    allowed = (marks[:, 2] < probability) & (slope < 0.72)
    xy, marks = xy[allowed], marks[allowed]
    lon, lat = cover.coordinates(xy)
    native = np.fromiter(
        (
            plant.taxon in cover.atlas.sample(y, x).native_candidates
            for x, y in zip(lon, lat, strict=True)
        ),
        dtype=bool,
        count=len(xy),
    )
    return xy[native], marks[native]


@cache
def sonoran_geometry(name, age, variant, detailed):
    if name != SAGUARO:
        recipe = microphylla if name == PALOVERDE else deltoidea
        return recipe.geometry(variant, detailed)
    mesh = saguaro(age, variant, detailed)
    maximum = max(
        np.linalg.norm(saguaro(age, variant, high)[SKIN][0][:, :2], axis=1).max()
        for high in (False, True)
    )
    return mesh, maximum


def sonoran_batches(plant, supported, eye, seed, source):
    xy, marks, heights, clearance = supported
    distance = np.linalg.norm(xy - eye, axis=1)
    is_cactus = plant.name == SAGUARO
    ages = (
        np.searchsorted((0.34, 0.54, 0.83), marks[:, 1])
        if is_cactus
        else np.zeros(len(xy), dtype=int)
    )
    forms = (VARIANTS * np.mod(17 * marks[:, 0], 1)).astype(int)
    scales = (
        (0.75 + 0.49 * np.mod(13 * marks[:, 0], 1))
        if is_cactus
        else (0.58 + 0.74 * np.mod(13 * marks[:, 0], 1))
    )
    yaw = 2 * np.pi * np.mod(marks[:, 1] * 21, 1)
    burial = 0.06 + 0.12 * scales if is_cactus else 0.035
    rows = np.column_stack((xy, heights - burial, yaw, scales))
    keys = np.column_stack((ages, forms))
    limits = np.zeros(len(xy))
    for age, form in np.unique(keys, axis=0):
        group = (ages == age) & (forms == form)
        limits[group] = max(
            sonoran_geometry(plant.name, int(age), int(form), high)[1]
            for high in (False, True)
        )
    fits = np.flatnonzero(clearance > 0.14 + scales * limits)
    rank = patch_density(source, xy[fits], seed ^ 0x213C, scale=0.125)
    chosen = fits[spaced_sites(xy[fits], rank, plant.spacing_m)]
    visible = np.zeros(len(xy), dtype=bool)
    visible[chosen] = distance[chosen] < plant.reach_m
    detailed = distance < (25 if is_cactus else 27) * scales
    for age, form in np.unique(keys[visible], axis=0):
        for high in (False, True):
            mask = visible & (ages == age) & (forms == form) & (detailed == high)
            if mask.any():
                geometry, _ = sonoran_geometry(plant.name, int(age), int(form), high)
                yield (
                    plant.name,
                    int(2 * (VARIANTS * age + form) + high),
                    geometry,
                    rows[mask],
                )


def sonoran_woody(cover, surfaces, eye, seed):
    # Region is evaluated per candidate. The surrounding probes avoid traversing
    # open surfaces for a scene whose atlas window is outside the Sonoran Desert.
    u, v = np.meshgrid((-216.0, 0.0, 216.0), (-216.0, 0.0, 216.0))
    _, regions = cover.land_cells(eye + np.column_stack((u.ravel(), v.ravel())))
    if not np.any(regions == SONORAN_DESERT):
        return
    for plant in POPULATIONS:
        xy, marks = sonoran_candidates(cover, plant, eye, seed)
        supported = rooted_open_sites(
            cover,
            surfaces,
            eye,
            plant.reach_m + plant.spacing_m,
            xy,
            marks,
            materials=(*OPEN_SURFACES, "scrub"),
        )
        if supported is not None:
            yield from sonoran_batches(plant, supported, eye, seed, cover.source)
