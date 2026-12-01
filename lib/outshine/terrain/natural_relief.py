"""World-anchored relief on fitted terrestrial supports."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import index_triangles
from outshine.materials.detail_coordinates import DetailFrame
from outshine.terrain.surface_relief import refine_surface_relief
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

TARGET_ERROR_PIXELS = 0.75
CONTACT_CLEARANCE_M = 0.22


@dataclass(frozen=True, slots=True)
class TerrainRelief:
    reach_m: float
    grid_m: float
    level_error_m: tuple[float, ...]
    broad_m: float
    narrow_m: float
    contact_fade_m: float


BEACH_RELIEF = TerrainRelief(42.0, 0.92, (0.012,), 0.15, 0.038, 1.6)
FOREST_RELIEF = TerrainRelief(35.0, 0.84, (0.016, 0.0064), 0.19, 0.055, 1.2)


def relief_reaches(recipe, focal, height_above_ground):
    reaches = []
    for error in recipe.level_error_m:
        slant = focal * error / TARGET_ERROR_PIXELS
        if slant <= height_above_ground:
            break
        horizontal = np.sqrt(slant**2 - height_above_ground**2)
        reaches.append(min(float(horizontal), recipe.reach_m))
    return tuple(reaches)


def relief_field(source, xyz, sample, recipe, seed):
    xy = xyz[:, :2]
    broad = 2 * patch_density(source, xy, seed ^ 0x5426, scale=0.57) - 1
    fine = 2 * patch_density(source, xy, seed ^ 0xA54B, scale=0.24) - 1
    offsets = np.array([[-0.8, 0], [0.8, 0], [0, -0.8], [0, 0.8]])
    adjacent = sample((xy[:, None] + offsets).reshape(-1, 2)).reshape(-1, 2, 2)
    safe = np.where(np.isfinite(adjacent), adjacent, xyz[:, 2, None, None])
    slope = np.linalg.norm(np.diff(safe, axis=2)[..., 0], axis=1) / 1.6
    runoff = smoothstep(np.clip((slope - 0.10) / 0.55, 0, 1))
    troughs = -(np.maximum(-fine, 0) ** 1.4)
    return recipe.broad_m * broad + recipe.narrow_m * (fine + runoff * (troughs - fine))


def natural_surface_relief(
    mesh,
    source,
    centre,
    focal,
    altitude_m,
    seed,
    recipe,
    *,
    reserve=None,
    exclusion=None,
    habitat=None,
    prior=None,
    organic=None,
):
    habitat_edge = habitat.boundary if habitat is not None else None

    def displacement(points, boundary, sample):
        xy = points[:, :2]
        distance = np.linalg.norm(xy - centre, axis=1)
        edge = shapely.distance(shapely.points(xy), boundary)
        if habitat_edge is not None:
            edge = np.minimum(edge, shapely.distance(shapely.points(xy), habitat_edge))
        full = recipe.reach_m * 0.63
        view = smoothstep(
            np.clip((recipe.reach_m - distance) / (recipe.reach_m - full), 0, 1)
        )
        contact = smoothstep(
            np.clip((edge - CONTACT_CLEARANCE_M) / recipe.contact_fade_m, 0, 1)
        )
        result = contact * view * relief_field(source, points, sample, recipe, seed)
        if organic is not None:
            result += organic(points, boundary, sample)
        if prior is not None:
            result *= prior.sample(xy)
        return result

    refined = refine_surface_relief(
        mesh,
        centre,
        displacement,
        reach_m=recipe.reach_m,
        step_m=recipe.grid_m,
        clearance_m=CONTACT_CLEARANCE_M,
        reserve=reserve,
        exclusion=exclusion,
        habitat=habitat,
        frame=DetailFrame.from_source(source),
        refinement_reaches_m=relief_reaches(recipe, focal, altitude_m),
    )
    return mesh if refined is mesh else index_triangles(*refined)
