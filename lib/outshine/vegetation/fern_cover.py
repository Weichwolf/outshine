"""Carry rooted tree-fern crowns into filtered ground reflectance."""

from functools import cache

import numpy as np
import shapely

from outshine.materials.palette import SURFACES
from outshine.vegetation.landscape_cover import (
    LandscapeCover,
    geographic_cover_grid,
    smooth_ramp,
)
from outshine.vegetation.riparian_ferns import FERN_COVER_REACH_M

TRANSFER_WIDTH_M = 26
REGIONAL_HANDOFF_M = 166
CROWN_FILTER_M = 0.08
CELLS_PER_DEGREE = 130_000
FOREST_RECEIVERS = frozenset((
    "forest floor", "ground", "regional soil", "regional wood", "forest roadside",
))


def fern_geometry_share(distance, reach):
    return 1 - smooth_ramp(distance, reach - TRANSFER_WIDTH_M, reach)


def near_fern_batches(stands, eye_xy):
    for plant, _, batches in stands:
        for profile, variant, meshes, placements in batches:
            distance = np.linalg.norm(placements[:, :2] - eye_xy, axis=1)
            share = fern_geometry_share(distance, plant.reach)
            keep = share > 0
            if keep.any():
                visible = placements[keep]
                visible[:, 4] *= np.sqrt(share[keep])
                yield profile, variant, meshes, visible


@cache
def fern_footprint(geometry, material, variant):
    from affine import Affine
    from rasterio.features import rasterize

    parts, radius = geometry(variant, False)
    vertices, faces = parts[material]
    triangles = shapely.polygons(vertices[faces, :2])
    valid = shapely.area(triangles) > 1e-8
    count = int(np.ceil(2 * radius / CROWN_FILTER_M))
    transform = Affine.translation(-radius, radius) * Affine.scale(CROWN_FILTER_M, -CROWN_FILTER_M)
    mask = rasterize(triangles[valid], out_shape=(count, count), transform=transform)
    area = np.count_nonzero(mask) * CROWN_FILTER_M**2
    return radius, min(2 * area / (np.pi * radius**2), 0.95)


def add_fern_crown(result, x, y, centre, radius, peak, unresolved, colour, roughness):
    left, right = x.searchsorted((centre[0] - radius, centre[0] + radius))
    lower, upper = y.searchsorted((centre[1] - radius, centre[1] + radius))
    if left == right or lower == upper:
        return
    squared = (
        (x[None, left:right] - centre[0])**2 + (y[lower:upper, None] - centre[1])**2
    )
    opacity = peak * np.maximum(1 - squared / radius**2, 0)
    # If geometry carries the complementary exponent, the product of the two
    # uncovered fractions is exactly the full-crown uncovered fraction.
    weight = -np.expm1(np.log1p(-opacity) * unresolved)
    pixels = result[lower:upper, left:right]
    pixels[..., :3] = weight[..., None] * colour + pixels[..., :3] * (1 - weight[..., None])
    pixels[..., 3] = weight + pixels[..., 3] * (1 - weight)
    pixels[..., 4] = weight * roughness + pixels[..., 4] * (1 - weight)


def riparian_fern_cover(source, eye_xy, stands):
    if not stands:
        return None
    # Keep world-anchored texel centres through a camera recenter.
    margin = FERN_COVER_REACH_M + 4
    anchor = np.array([source.lon, source.lat])
    lower, upper = (eye_xy + np.array([-margin, margin])[:, None]) / source.metres + anchor
    grid, _, transform = geographic_cover_grid(source, lower, upper, CELLS_PER_DEGREE)
    pixels = np.zeros((*grid.shape[:2], 5), dtype="f4")
    x, y = grid[0, :, 0], grid[:, 0, 1]
    for plant, material, batches in stands:
        colour, roughness = SURFACES[material]
        colour = 0.76 * np.asarray(colour)
        for _, variant, _, placements in batches:
            radius, peak = fern_footprint(plant.geometry, material, variant // 2)
            distance = np.linalg.norm(placements[:, :2] - eye_xy, axis=1)
            unresolved = 1 - fern_geometry_share(distance, plant.reach)
            unresolved *= 1 - smooth_ramp(distance, REGIONAL_HANDOFF_M, FERN_COVER_REACH_M)
            draw = unresolved > 0
            for pose, amount in zip(placements[draw], unresolved[draw], strict=True):
                add_fern_crown(
                    pixels, x, y, pose[:2], radius * pose[4], peak, amount, colour, roughness,
                )
    encoded = np.rint(np.clip(pixels, 0, 1) * 255).astype(np.uint8)
    return LandscapeCover(
        encoded[..., :4].copy(), transform, FOREST_RECEIVERS, roughness=encoded[..., 4].copy(),
    )
