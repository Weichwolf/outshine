"""Resolve coarse organic relief on fitted forest floors."""

import numpy as np
import shapely

from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.ground_surface import TRAIL_LITTER_REACH_M, margin_weights
from outshine.terrain.natural_relief import FOREST_RELIEF, natural_surface_relief
from outshine.terrain.surface_relief import refine_surface_relief
from outshine.vegetation.atlas import CELLS_PER_DEGREE
from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.woodland_prior import TREE_COVER

TROPICAL_MOIST_BROADLEAF_BIOME = 1
TEMPERATE_BROADLEAF_BIOME = 4
MONTANE_GRASSLAND_BIOME = 10
TROPICAL_WOODLAND_RELIEF = 0.80
MONTANE_WOODLAND_RELIEF = 0.70
FULL_RELIEF_REACH_M = 17.0
RELIEF_REACH_M = 26.0
CLEARANCE_M = 0.22
GRID_STEP_M = 0.43


def woodland_relief_prior(atlas, source, eye_xy, *, reach_m=RELIEF_REACH_M):
    """Use a regional prior with canopy evidence in tropical and montane mosaics."""
    origin = np.array([source.lon, source.lat])
    extent = (
        origin
        + (eye_xy + np.array([-reach_m, reach_m])[:, None])
        / source.metres
    )
    first, last = np.floor(extent * CELLS_PER_DEGREE).astype(int) + [[-1], [2]]
    longitude = (np.arange(first[0], last[0]) + 0.5) / CELLS_PER_DEGREE
    latitude = (np.arange(first[1], last[1]) + 0.5) / CELLS_PER_DEGREE
    cover, regions = atlas.land_cells(
        np.clip(latitude, -90, 90)[:, None], ((longitude + 180) % 360 - 180)[None, :]
    )
    biome_groups = {}
    for key, value in atlas.manifest["ecoregions"].items():
        biome_groups.setdefault(int(value[1]), []).append(int(key))
    weight = np.isin(regions, biome_groups.get(TEMPERATE_BROADLEAF_BIOME, [])).astype(
        "f4"
    )
    for biome, strength in (
        (TROPICAL_MOIST_BROADLEAF_BIOME, TROPICAL_WOODLAND_RELIEF),
        (MONTANE_GRASSLAND_BIOME, MONTANE_WOODLAND_RELIEF),
    ):
        weight[
            (cover == TREE_COVER) & np.isin(regions, biome_groups.get(biome, []))
        ] = strength
    if not weight.any():
        return None
    centre = (np.array([longitude[0], latitude[0]]) - origin) * source.metres
    return TerrainExposure(weight, centre, source.metres / CELLS_PER_DEGREE)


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
    metres = np.clip(0.066 * age + 0.020 * shelter, -0.063, 0.072)
    taper = fade[active] ** 2 * (3 - 2 * fade[active])
    result[active] = metres * taper * rim**2 * (3 - 2 * rim)
    return result
