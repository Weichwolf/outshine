"""Resolve coarse organic relief on fitted forest floors."""

import numpy as np
import shapely

from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    partition_triangles,
)
from outshine.vegetation.atlas import CELLS_PER_DEGREE
from outshine.vegetation.open_cover import mesh_footprint
from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.woodland_prior import TREE_COVER

TEMPERATE_BROADLEAF_BIOME = 4
MONTANE_GRASSLAND_BIOME = 10
MONTANE_WOODLAND_RELIEF = 0.70
FULL_RELIEF_REACH_M = 17.0
RELIEF_REACH_M = 26.0
CLEARANCE_M = 0.22
GRID_STEP_M = 0.43
FOOTPRINT_CLOSE_M = 0.002


def woodland_relief_prior(atlas, source, eye_xy):
    """Use a regional prior and require local canopy evidence in montane mosaics."""
    origin = np.array([source.lon, source.lat])
    extent = (
        origin
        + (eye_xy + np.array([-RELIEF_REACH_M, RELIEF_REACH_M])[:, None])
        / source.metres
    )
    first, last = np.floor(extent * CELLS_PER_DEGREE).astype(int) + [[-1], [2]]
    longitude = (np.arange(first[0], last[0]) + 0.5) / CELLS_PER_DEGREE
    latitude = (np.arange(first[1], last[1]) + 0.5) / CELLS_PER_DEGREE
    cover, regions = atlas.land_cells(
        np.clip(latitude, -90, 90)[:, None], ((longitude + 180) % 360 - 180)[None, :]
    )
    biomes = atlas.manifest["ecoregions"]
    temperate = [
        int(key)
        for key, value in biomes.items()
        if int(value[1]) == TEMPERATE_BROADLEAF_BIOME
    ]
    montane = [
        int(key)
        for key, value in biomes.items()
        if int(value[1]) == MONTANE_GRASSLAND_BIOME
    ]
    weight = np.isin(regions, temperate).astype("f4")
    weight[(cover == TREE_COVER) & np.isin(regions, montane)] = MONTANE_WOODLAND_RELIEF
    if not weight.any():
        return None
    centre = (np.array([longitude[0], latitude[0]]) - origin) * source.metres
    return TerrainExposure(weight, centre, source.metres / CELLS_PER_DEGREE)


def woodland_floor_relief(mesh, source, eye_xy, seed, *, reserve=None, prior=None):
    """Refine existing support and keep its perimeter and route contacts fixed."""
    original, faces = np.asarray(mesh[0], dtype=float), np.asarray(mesh[1], dtype=int)
    if not len(faces):
        return mesh
    corners = original[faces, :2]
    lo, hi = eye_xy - RELIEF_REACH_M, eye_xy + RELIEF_REACH_M
    near = np.all(corners.max(axis=1) >= lo, axis=1) & np.all(
        corners.min(axis=1) <= hi, axis=1
    )
    if not near.any():
        return mesh
    support = (original, faces[near])
    # A non-conforming parent edge can leave a sliver far narrower than the
    # sampled relief. It is not a trail or a bank.
    footprint = (
        mesh_footprint(support).buffer(FOOTPRINT_CLOSE_M).buffer(-FOOTPRINT_CLOSE_M)
    )
    if reserve is not None:
        footprint = footprint.difference(mesh_footprint(reserve))
    boundary = footprint.boundary
    area = footprint.buffer(-CLEARANCE_M, quad_segs=4).intersection(
        shapely.box(*lo, *hi)
    )
    if area.is_empty:
        return mesh
    sample = indexed_surface_elevations(support)

    cuts = []
    for axis in (0, 1):
        positions = (
            np.arange(np.ceil(lo[axis] / GRID_STEP_M), np.ceil(hi[axis] / GRID_STEP_M))
            * GRID_STEP_M
        )
        lines = np.broadcast_to([lo, hi], (len(positions), 2, 2)).copy()
        lines[:, :, axis] = positions[:, None]
        cuts.extend(shapely.intersection(shapely.linestrings(lines), area))

    vertices, triangles = [original], [faces[~near]]
    size = len(original)
    for detailed, points, indices in partition_triangles(
        original,
        faces[near],
        np.zeros(near.sum(), dtype=int),
        (False, True),
        {1: area},
        breaks=cuts,
    ):
        if detailed:
            used, local = np.unique(indices, return_inverse=True)
            points = points[used].copy()
            relief = organic_relief(points, source, eye_xy, boundary, sample, seed)
            if prior is not None:
                relief *= prior.sample(points[:, :2])
            points[:, 2] += relief
            indices = local.reshape(indices.shape)
        if points is original:
            triangles.append(indices)
        else:
            vertices.append(points)
            triangles.append(indices + size)
            size += len(points)
    return np.concatenate(vertices), np.concatenate(triangles)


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
