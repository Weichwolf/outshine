"""Resolve bedrock ledges where the regional geology and fitted slope agree."""

import numpy as np
import shapely

from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.sandstone import PENINSULA_SANDSTONE_UNIT, sandstone_weights
from outshine.terrain.surface_relief import refine_surface_relief
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

PENINSULA_RELIEF_REACH_M = 214.0
EXPOSURE_STEP_M = 9.0
LEDGE_STEP_M = 1.85
CONTACT_M = 1.10
MIN_EXPOSURE = 0.28


def bedding_relief(points, source, seed):
    xy = points[:, :2]
    broad = patch_density(source, xy, seed ^ 0x12D8, scale=5.9)
    joints = patch_density(source, xy, seed ^ 0xC4A1, scale=1.2)
    sill = points[:, 2] + source.datum + 0.85 * (broad - 0.5)
    principal = np.remainder(sill / 5.08, 1)
    secondary = np.remainder((sill + 0.35 * (joints - 0.5)) / 3.17, 1)
    ledge = smoothstep(np.clip((principal - 0.50) / 0.40, 0, 1)) - principal
    seam = smoothstep(np.clip((secondary - 0.48) / 0.48, 0, 1)) - secondary
    return (1.97 + 0.85 * broad) * ledge + (0.11 + 0.39 * joints) * seam


def peninsula_sandstone_relief(mesh, atlas, source, dem, centre, seed, *, reserve):
    reach = PENINSULA_RELIEF_REACH_M
    low = np.floor((centre - reach) / EXPOSURE_STEP_M) * EXPOSURE_STEP_M
    high = centre + reach + 2 * EXPOSURE_STEP_M
    x, y = (np.arange(a, b, EXPOSURE_STEP_M) for a, b in zip(low, high, strict=True))
    points = np.stack(np.meshgrid(x, y), axis=-1)
    xy = points.reshape(-1, 2)
    exposure = sandstone_weights(
        atlas, source, dem, np.c_[xy, np.zeros(len(xy))], PENINSULA_SANDSTONE_UNIT
    ).reshape(points.shape[:2])
    selected = points[exposure > MIN_EXPOSURE]
    if not len(selected):
        return mesh
    half_step = EXPOSURE_STEP_M / 2
    cells = shapely.box(*(selected - half_step).T, *(selected + half_step).T)
    habitat = shapely.union_all(cells).buffer(4.0, quad_segs=2)
    prior = TerrainExposure(exposure, low, np.full(2, EXPOSURE_STEP_M))

    def displacement(vertices, distance_to_boundary, _):
        xy = vertices[:, :2]
        distance = np.max(np.abs(xy - centre), axis=1)
        range_weight = smoothstep(np.clip((reach - distance) / 28, 0, 1))
        sites = shapely.points(xy)
        setback = np.minimum(
            shapely.distance(sites, habitat.boundary),
            distance_to_boundary(xy, CONTACT_M + 5.4),
        )
        edge = smoothstep(np.clip((setback - CONTACT_M) / 5.4, 0, 1))
        amount = smoothstep(np.clip((prior.sample(xy) - MIN_EXPOSURE) / 0.59, 0, 1))
        return edge * amount * range_weight * bedding_relief(vertices, source, seed)

    return refine_surface_relief(
        mesh, centre, displacement, reach_m=reach, step_m=LEDGE_STEP_M,
        clearance_m=CONTACT_M, reserve=reserve, habitat=habitat,
    )
