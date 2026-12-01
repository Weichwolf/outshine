"""Resolve coarse organic relief on fitted forest floors."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.terrain.exposure import TerrainExposure, land_cell_window
from outshine.terrain.ground_surface import TRAIL_LITTER_REACH_M, margin_weights
from outshine.terrain.natural_relief import (
    FOREST_RELIEF,
    natural_surface_relief,
    natural_surface_reliefs,
)
from outshine.terrain.surface_relief import refine_surface_relief
from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.woodland_prior import TREE_COVER, coherent_tree_cover

TROPICAL_MOIST_BROADLEAF_BIOME = 1
TEMPERATE_BROADLEAF_BIOME = 4
TEMPERATE_CONIFER_BIOME = 5
BOREAL_FOREST_BIOME = 6
MONTANE_GRASSLAND_BIOME = 10
CANOPY_RELIEF = {
    TROPICAL_MOIST_BROADLEAF_BIOME: 0.80,
    MONTANE_GRASSLAND_BIOME: 0.70,
}
CONIFER_CANOPY_RELIEF = {
    TEMPERATE_CONIFER_BIOME: 0.75,
    BOREAL_FOREST_BIOME: 0.65,
}
FULL_RELIEF_REACH_M = 17.0
RELIEF_REACH_M = 26.0
CLEARANCE_M = 0.22
GRID_STEP_M = 0.43
MAX_ORGANIC_RISE_M = 0.072
CONIFER_RELIEF = replace(
    FOREST_RELIEF, grid_m=2.44, level_error_m=(), adaptive_levels=4,
)


def woodland_relief_prior(atlas, source, eye_xy, *, reach_m=RELIEF_REACH_M, conifers=False):
    """Weight relief by climate and mapped canopy on the fitted forest floor."""
    cover, regions, anchor, pitch = land_cell_window(atlas, source, eye_xy, reach_m)
    biome_groups = {}
    for key, value in atlas.manifest["ecoregions"].items():
        biome_groups.setdefault(int(value[1]), []).append(int(key))
    if conifers:
        weight = np.zeros(regions.shape, dtype="f4")
        trees = coherent_tree_cover(cover)
        bands = CONIFER_CANOPY_RELIEF
    else:
        weight = np.isin(regions, biome_groups.get(TEMPERATE_BROADLEAF_BIOME, [])).astype("f4")
        trees = cover == TREE_COVER
        bands = CANOPY_RELIEF
    for biome, strength in bands.items():
        weight[trees & np.isin(regions, biome_groups.get(biome, []))] = strength
    if not weight.any():
        return None
    return TerrainExposure(weight, anchor, pitch)


def trail_litter_weights(edge, vertices, source, seed):
    """Taper deposited litter into the tread with metre-scale pockets at the edge."""
    xy = np.asarray(vertices)[:, :2]
    deposits = patch_density(source, xy, seed ^ 0xF231, scale=0.24)
    width = 0.22 + (TRAIL_LITTER_REACH_M - 0.22) * deposits
    fade = margin_weights(edge, xy, width)
    return fade**2 * (3 - 2 * fade)


def woodland_floor_relief(
    mesh, source, eye_xy, seed, *, reserve=None, prior=None, exclusion=None,
    focal=None, altitude_m=0.0,
):
    def organic(points, boundary, sample):
        return organic_relief(points, source, eye_xy, boundary, sample, seed)

    if focal is not None:
        return natural_surface_relief(
            mesh, source, eye_xy, focal, altitude_m, seed, FOREST_RELIEF,
            reserve=reserve,
            exclusion=exclusion,
            prior=prior,
            organic=organic,
        )

    def displacement(points, boundary, sample):
        relief = organic(points, boundary, sample)
        if prior is not None:
            relief *= prior.sample(points[:, :2])
        return relief

    return refine_surface_relief(
        mesh,
        eye_xy,
        displacement,
        reach_m=RELIEF_REACH_M,
        step_m=GRID_STEP_M,
        clearance_m=CLEARANCE_M,
        reserve=reserve,
        exclusion=exclusion,
    )


def conifer_floor_relief(
    meshes, source, centre, focal, altitude_m, seed, *, reserve, prior, exclusion, ground,
):
    def organic(points, boundary, sample):
        return organic_relief(points, source, centre, boundary, sample, seed)

    return natural_surface_reliefs(
        meshes, source, centre, focal, altitude_m, seed, CONIFER_RELIEF,
        reserve=reserve, prior=prior, exclusion=exclusion, organic=organic, reference_ground=ground,
    )


def organic_relief(points, source, eye_xy, boundary, sample, seed):
    xy = points[:, :2]
    distance = np.linalg.norm(xy - eye_xy, axis=1)
    fade = np.clip(
        (RELIEF_REACH_M - distance) / (RELIEF_REACH_M - FULL_RELIEF_REACH_M), 0, 1
    )
    active = fade > 0
    points, xy = points[active], xy[active]
    result = np.zeros(len(distance))
    if not active.any():
        return result
    setback = shapely.distance(shapely.points(xy), boundary)
    rim = np.clip((setback - CLEARANCE_M) / 0.89, 0, 1)

    # Estimate shelter using the original floor around each point. A planar
    # slope has zero curvature. Holes and surfaces outside the floor contribute
    # the centre height so they cannot create false hollows.
    probes = xy[:, None, :] + np.array([[-1.2, 0], [1.2, 0], [0, -1.2], [0, 1.2]])
    elevations = sample(probes.reshape(-1, 2)).reshape(-1, 2, 2)
    opposed = np.isfinite(elevations).all(axis=2)
    safe = np.where(opposed[..., None], elevations, points[:, 2, None, None])
    cross = safe.mean(axis=2) - points[:, 2, None]
    shelter = np.clip(cross.sum(axis=1) / (0.075 * opposed.sum(axis=1).clip(1)), -1, 1)
    broad = patch_density(source, xy, seed ^ 0x64F5, scale=0.48)
    pockets = patch_density(source, xy, seed ^ 0xE733, scale=0.21)
    age = np.tanh(3 * (0.72 * broad + 0.28 * pockets - 0.5))
    metres = np.clip(0.066 * age + 0.020 * shelter, -0.063, MAX_ORGANIC_RISE_M)
    taper = fade[active] ** 2 * (3 - 2 * fade[active])
    result[active] = metres * taper * rim**2 * (3 - 2 * rim)
    return result
