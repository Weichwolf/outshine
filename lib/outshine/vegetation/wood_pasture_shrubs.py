"""Place the mapped shrub layer of evergreen oak pasture on solved ground."""

from functools import cache

import numpy as np
import shapely

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.lavandula import pedunculata
from outshine.vegetation.plants.retama import sphaerocarpa
from outshine.vegetation.wood_pasture import DEHESA_UNIT
from outshine.vegetation.woodland_sites import spaced_sites

SHRUBS = (pedunculata, sphaerocarpa)
FORMATIONS = ("Cantuesares", "Retamares")
REACH_M = 82.0
STEM_SPACING_M = 0.52
CANDIDATES_M2 = 1.35


def shrub_layer(cover, xy):
    lon, lat = cover.coordinates(xy)
    atlas = cover.atlas
    indices, _ = atlas.observed_cells(lat, lon)
    land, _ = atlas.land_cells(lat, lon)
    present = atlas.observation_mask(indices, (DEHESA_UNIT,)) & np.isin(
        land, (10, 20, 30)
    )
    species = np.full(len(xy), -1)
    fraction, height = np.zeros((2, len(xy)))
    for index in np.unique(indices[present]):
        record = atlas.observations[index]
        formation = record.shrub_formation or ""
        for kind, prefix in enumerate(FORMATIONS):
            if (
                formation.startswith(prefix)
                and record.shrub_cover_pct
                and record.shrub_height_dm
            ):
                keep = present & (indices == index)
                species[keep] = kind
                fraction[keep] = record.shrub_cover_pct / 100
                height[keep] = record.shrub_height_dm / 10
                break
    for kind, recipe in enumerate(SHRUBS):
        fraction[(species == kind) & ~atlas.native_mask(lat, lon, recipe.TAXON_ID)] = 0
    return species, fraction, height


@cache
def dimensions(kind, form):
    recipe = SHRUBS[kind]
    products, near_radius = recipe.geometry(form, True)
    _, far_radius = recipe.geometry(form, False)
    height = max(vertices[:, 2].max() for vertices, _ in products.values())
    return max(near_radius, far_radius), height


def pasture_shrub_batches(cover, surfaces, eye, seed):
    centre = eye[:2]
    halo = REACH_M + STEM_SPACING_M
    candidates = list(
        tile_sites(
            cover.source,
            centre,
            halo,
            seed ^ 0xC6D2,
            density=CANDIDATES_M2,
            cell_size=4,
        )
    )
    if not candidates:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    species, fraction, height = shrub_layer(cover, xy)
    active = fraction > 0
    xy, marks, species, fraction, height = (
        values[active] for values in (xy, marks, species, fraction, height)
    )
    if not len(xy):
        return
    form = np.minimum(3, np.floor(4 * marks[:, 0])).astype(int)
    sizes = np.asarray(
        [
            [dimensions(kind, variant) for variant in range(4)]
            for kind in range(len(SHRUBS))
        ]
    )
    radius, base_height = sizes[species, form].T
    scale = height / base_height * (0.65 + 0.79 * marks[:, 1])
    # The upper tail leaves some tall individuals inside the low surveyed layer.
    crown_area = np.pi * (0.82 * scale * radius) ** 2
    patch = patch_density(cover.source, xy, seed ^ 0x88C8, scale=1.8)
    density = fraction / (CANDIDATES_M2 * crown_area)
    keep = marks[:, 2] < density * (0.07 + 2.4 * smooth_ramp(patch, 0.20, 0.85) ** 1.6)
    xy, marks, species, form, scale, radius = (
        values[keep] for values in (xy, marks, species, form, scale, radius)
    )
    indices = np.arange(len(xy))
    support = rooted_open_sites(
        cover,
        surfaces,
        centre,
        halo,
        xy,
        np.column_stack((marks, indices)),
        materials=SOIL_MATERIALS,
        overhang=True,
    )
    if support is None:
        return
    xy, marked, elevations, clearance = support
    occupied = shapely.union_all(
        [
            shapely.make_valid(geometry)
            for layer, geometry, _ in cover.source.features
            if layer in ("building", "water")
        ]
    )
    if not occupied.is_empty:
        clearance = np.minimum(clearance, shapely.distance(shapely.points(xy), occupied))
    indices = marked[:, 3].astype(int)
    species, form, scale, radius = (
        values[indices] for values in (species, form, scale, radius)
    )
    fits = clearance > radius * scale + 0.04
    xy, marked, elevations, species, form, scale = (
        values[fits] for values in (xy, marked, elevations, species, form, scale)
    )
    spacing = spaced_sites(xy, marked[:, 0], STEM_SPACING_M)
    distance = np.linalg.norm(xy - centre, axis=1)
    fade = 1 - smooth_ramp(distance, REACH_M - 15, REACH_M)
    present = spacing & (np.mod(97 * marked[:, 1], 1) < fade)
    detail = distance < 19
    yaw = 2 * np.pi * np.mod(17 * marked[:, 0], 1)
    for kind, recipe in enumerate(SHRUBS):
        for variant in range(4):
            for lod, detailed in enumerate((False, True)):
                keep = (
                    present
                    & (species == kind)
                    & (form == variant)
                    & (detail == detailed)
                )
                if keep.any():
                    geometry, _ = recipe.geometry(variant, detailed)
                    poses = np.column_stack(
                        (xy[keep], elevations[keep] - 0.025, yaw[keep], scale[keep])
                    )
                    yield recipe.TAXON_ID, 2 * variant + lod, geometry, poses
