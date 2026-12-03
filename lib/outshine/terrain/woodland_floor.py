"""Resolve coarse organic relief on fitted forest floors."""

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
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.woodland_prior import TREE_COVER, coherent_tree_cover
from outshine.water.shore_grade import segment_index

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
MAX_TRAIL_SHOULDER_RISE_M = 0.10
TRAIL_RELIEF_REACH_M = 1.75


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
    focal=None, altitude_m=0.0, coarse_contacts=None, trail_edges=None, edge_projection=None,
):
    shoulder = (
        trail_shoulder_relief(trail_edges, source, seed)
        if trail_edges is not None and not trail_edges.is_empty else None
    )

    def organic(points, sample, setback):
        relief = organic_relief(points, source, sample, seed, setback)
        if shoulder is not None:
            relief += shoulder(points[:, :2], sample, setback)
        return relief

    if focal is not None:
        return natural_surface_relief(
            mesh, source, eye_xy, focal, altitude_m, seed, FOREST_RELIEF,
            reserve=reserve,
            exclusion=exclusion,
            prior=prior,
            organic=organic,
            coarse_contacts=coarse_contacts,
            edge_projection=edge_projection,
        )

    def displacement(points, distance_to_boundary, sample):
        setback = distance_to_boundary(points[:, :2], CLEARANCE_M + 0.89)
        relief = organic(points, sample, setback)
        distance = np.linalg.norm(points[:, :2] - eye_xy, axis=1)
        fade = np.clip(
            (RELIEF_REACH_M - distance) / (RELIEF_REACH_M - FULL_RELIEF_REACH_M), 0, 1
        )
        relief *= fade**2 * (3 - 2 * fade)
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
    coarse_contacts=None,
):
    def organic(points, sample, setback):
        return organic_relief(points, source, sample, seed, setback)

    return natural_surface_reliefs(
        meshes, source, centre, focal, altitude_m, seed, FOREST_RELIEF,
        reserve=reserve, prior=prior, exclusion=exclusion, organic=organic, reference_ground=ground,
        coarse_contacts=coarse_contacts,
    )


def organic_relief(points, source, sample, seed, setback):
    xy = points[:, :2]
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
    return metres * rim**2 * (3 - 2 * rim)


def trail_shoulder_relief(edges, source, seed):
    """Cut pockets into the uphill edge and gather deposits on the lower shoulder."""
    index, _ = segment_index((edges,))
    start, end = shapely.get_coordinates(index.geometries).reshape(-1, 2, 2).transpose(1, 0, 2)
    sides = end - start
    lengths2 = np.einsum("ij,ij->i", sides, sides)

    def displacement(xy, sample, setback):
        relief = np.zeros(len(xy))
        hits, distance = index.query_nearest(
            shapely.points(xy), max_distance=TRAIL_RELIEF_REACH_M,
            all_matches=False, return_distance=True,
        )
        rows, segments = hits
        keep = (distance > CLEARANCE_M) & (setback[rows] > CLEARANCE_M) & (lengths2[segments] > 0)
        rows, segments, distance = rows[keep], segments[keep], distance[keep]
        if not len(rows):
            return relief

        side = sides[segments]
        offset = xy[rows] - start[segments]
        station = np.clip(np.einsum("ij,ij->i", offset, side) / lengths2[segments], 0, 1)
        rim = start[segments] + station[:, None] * side
        outward = (xy[rows] - rim) / distance[:, None]
        across = rim[:, None] + outward[:, None] * np.array([0.40, 1.15])[None, :, None]
        tangent = side / np.sqrt(lengths2[segments, None])
        along = (rim + 0.55 * outward)[:, None] + tangent[:, None] * np.array([-0.75, 0.75])[None, :, None]
        heights = sample(np.concatenate((across, along), axis=1).reshape(-1, 2)).reshape(-1, 4)
        valid = np.isfinite(heights[:, :2]).all(axis=1)
        rows, distance, rim, heights = rows[valid], distance[valid], rim[valid], heights[valid]
        grade = (heights[:, 1] - heights[:, 0]) / 0.75
        along_grade = np.zeros(len(heights))
        known = np.isfinite(heights[:, 2:]).all(axis=1)
        along_grade[known] = np.abs(heights[known, 3] - heights[known, 2]) / 1.5

        pockets = patch_density(source, rim, seed ^ 0xA6F2, scale=0.22)
        litter = patch_density(source, rim, seed ^ 0xF231, scale=0.24)
        contact = smooth_ramp(setback[rows], CLEARANCE_M, 0.64)
        outside = 1 - smooth_ramp(distance, 0.78 + 0.31 * pockets, TRAIL_RELIEF_REACH_M)
        runoff = smooth_ramp(along_grade, 0.035, 0.175)
        downhill = smooth_ramp(-grade, 0.04, 0.26)
        exposed = np.maximum(smooth_ramp(grade, 0.045, 0.32), 0.80 * runoff * (1 - 0.64 * downhill))
        cut = (0.108 + 0.110 * pockets) * exposed
        cut *= smooth_ramp(distance, CLEARANCE_M, 0.61) * (1 - smooth_ramp(distance, 0.61, 1.45))
        fill = MAX_TRAIL_SHOULDER_RISE_M * (0.28 + 0.72 * litter)
        fill *= downhill * (1 - smooth_ramp(-grade, 0.44, 0.78)) * (1 - 0.64 * runoff)
        fill *= smooth_ramp(distance, 0.34, 0.83)
        relief[rows] = contact * outside * (fill - cut)
        return relief

    return displacement
