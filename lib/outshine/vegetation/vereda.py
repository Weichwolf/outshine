"""Layered vegetation on observed moist banks of Cerrado headwaters."""

from dataclasses import replace
from functools import cache

import numpy as np
import shapely

from outshine.vegetation.cerrado import CERRADO
from outshine.vegetation.florida_wetlands import wetland_tuft
from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.plants.mauritia import flexuosa
from outshine.vegetation.woodland_prior import atlas_cover_regions
from outshine.vegetation.woodland_shrubs import prototype, shrub_mesh, shrub_plan

VEREDA_MARGIN = "BR-TO-JALAPAO:moist-cover"
VEREDA_CORE = "BR-TO-JALAPAO:strong-moist-cover"
VEREDA_UNITS = frozenset((VEREDA_MARGIN, VEREDA_CORE))
GRASS_REACH_M = 155.0

BURITI = ObservedPlant(
    flexuosa.TAXON_ID,
    flexuosa.PROFILE,
    frozenset((VEREDA_CORE,)),
    flexuosa.buriti,
    reach=225,
    spacing=7.4,
    candidates_m2=0.025,
    patch_m=8.5,
    fine_reach=48,
    salt=0xB198,
    scale=(0.74, 1.15),
    burial_m=0.03,
)
UNDERSTORY = ObservedPlant(
    "",
    "vereda broadleaf understory",
    VEREDA_UNITS,
    lambda variant, detail: prototype(True, variant),
    reach=205,
    spacing=1.7,
    candidates_m2=0.19,
    patch_m=4.3,
    fine_reach=0,
    salt=0x98A3,
    scale=(0.63, 1.6),
)


@cache
def gallery_tree(variant, detailed):
    model = shrub_plan(True, variant)
    stem, limbs, shoots = model.levels
    wood = replace(
        model,
        levels=(
            replace(stem, length=2.9 + 0.70 * variant, base_radius=0.070),
            replace(
                limbs,
                branches=16,
                length=1.6 + 0.18 * variant,
                base_radius=0.025,
                first=0.46,
                angle=1.10,
                angle_tip=0.67,
                length_shape="rounded",
            ),
            replace(shoots, length=0.72, branches=13, leaf_internode=0.024),
        ),
    )
    return shrub_mesh(
        wood,
        "shrub wood",
        "sapling leaves",
        leaf_group=0 if detailed else 4,
        wood_orders=3 if detailed else 2,
    )


GALLERY = ObservedPlant(
    "",
    "vereda gallery broadleaf",
    frozenset((VEREDA_CORE,)),
    gallery_tree,
    reach=225,
    spacing=3.5,
    candidates_m2=0.075,
    patch_m=5.8,
    fine_reach=35,
    salt=0x57A0,
    scale=(0.75, 1.2),
)


def vereda_banks(cover, water_plan):
    if cover is None or not any(
        unit in cover.atlas.observation_indices for unit in VEREDA_UNITS
    ):
        return None
    source = cover.source
    channels = shapely.union_all(
        [
            geometry
            for layer, geometry, tags in source.features
            if layer == "waterway"
            and tags.get("class") in ("stream", "river")
            and not tags.get("brunnel")
        ]
    )
    if channels.is_empty:
        return None

    def select(lat, lon):
        observations, _ = cover.atlas.observed_cells(lat, lon)
        _, regions = cover.atlas.land_cells(lat, lon)
        return (regions == CERRADO) & cover.atlas.observation_mask(
            observations, VEREDA_UNITS
        )

    observations = atlas_cover_regions(
        cover.atlas, source, 325, "observed_vegetation", select
    )
    wet = shapely.union_all(
        [channels.buffer(2.5), *(body.footprint for body in water_plan)]
    )
    banks = observations.intersection(channels.buffer(65)).difference(wet)
    if banks.is_empty:
        return None
    shapely.prepare(banks)
    return banks


def vereda_sites(cover, banks, eye, halo, seed, density, patch_m):
    batches = list(
        tile_sites(
            cover.source,
            eye,
            halo,
            seed,
            density=density,
            cell_size=8,
            footprint=banks,
        )
    )
    if not batches:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*batches, strict=True))
    patch = patch_density(cover.source, xy, seed ^ 0x1AC8, scale=patch_m)
    inside = np.clip(shapely.distance(banks.boundary, shapely.points(xy)) / 6, 0, 1)
    keep = marks[:, 2] < (0.24 + 0.72 * patch) * (0.44 + 0.56 * inside)
    return xy[keep], marks[keep]


def vereda_woody(cover, banks, surfaces, eye, seed):
    for plant in (UNDERSTORY, GALLERY, BURITI):
        halo = plant.reach + plant.spacing
        sites = vereda_sites(
            cover,
            banks,
            eye,
            halo,
            seed ^ plant.salt,
            plant.candidates_m2,
            plant.patch_m,
        )
        if sites is None:
            continue
        xy, marks = sites
        if plant.units != VEREDA_UNITS:
            lon, lat = cover.coordinates(xy)
            observed, _ = cover.atlas.observed_cells(lat, lon)
            active = cover.atlas.observation_mask(observed, plant.units)
            if plant.taxon:
                active &= cover.atlas.native_mask(lat, lon, plant.taxon)
            xy, marks = xy[active], marks[active]
        yield from rooted_woody_batches(
            cover,
            plant,
            surfaces,
            eye,
            halo,
            xy,
            marks,
            minimum_fit=0.8,
            habitat=banks,
            overhang=bool(plant.taxon),
        )


def vereda_graminoids(cover, banks, surfaces, eye, seed):
    sites = vereda_sites(cover, banks, eye, GRASS_REACH_M, seed ^ 0xD260, 2.8, 1.7)
    if sites is None:
        return
    rooted = rooted_open_sites(
        cover, surfaces, eye, GRASS_REACH_M, *sites, habitat=banks
    )
    if rooted is None:
        return
    xy, marks, heights, clearance = rooted
    variants = np.floor(4 * marks[:, 0]).astype(int)
    detail = np.linalg.norm(xy - eye, axis=1) < 22
    anchors = np.column_stack((xy, heights))
    angles = marks[:, 1] * 2 * np.pi
    for variant in np.unique(variants):
        for fine in (False, True):
            mesh, radius = wetland_tuft(int(variant), fine)
            size = np.minimum(0.56 + 0.48 * marks[:, 0], (clearance - 0.015) / radius)
            keep = (variants == variant) & (detail == fine) & (size > 0.24)
            if keep.any():
                yield (
                    "grass blades",
                    *scatter_mesh(mesh, anchors[keep], angles[keep], size[keep]),
                )
