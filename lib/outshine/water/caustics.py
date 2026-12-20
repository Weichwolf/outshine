"""Local solar irradiance from the shared short wind waves."""

from dataclasses import dataclass
from math import ceil

import numpy as np
from scipy.ndimage import gaussian_filter

from outshine.materials.palette import WATER_IOR

TEXEL_M = 0.015
SIDE_TEXELS = 512
RAY_PADDING_TEXELS = ceil(0.8 / TEXEL_M)
DEPTH_STEP_M = 0.2
ATLAS_SIDE = 4
DEPTH_LAYERS = ATLAS_SIDE**2
EDGE_FADE_START = 0.72
DEPTH_FADE_START_M = 2.0
DEPTH_LIMIT_M = (DEPTH_LAYERS - 1) * DEPTH_STEP_M


@dataclass(frozen=True)
class WaterCaustics:
    pixels: np.ndarray
    transform: tuple[float, float, float, float]
    flat_slope: tuple[float, float]

    def layers(self):
        return self.pixels.reshape(
            ATLAS_SIDE, SIDE_TEXELS, ATLAS_SIDE, SIDE_TEXELS
        ).transpose(0, 2, 1, 3).reshape(DEPTH_LAYERS, SIDE_TEXELS, SIDE_TEXELS)


def sees_caustic_depth(view, look, focal):
    """Reject camera frusta that lie entirely below the supported depth band."""
    if view is None or view.depth < DEPTH_LIMIT_M:
        return True
    # This cone encloses the 1280×720 reference frustum, including its corners.
    pixel_radius = np.hypot(640, 360)
    edge_tilt = pixel_radius / np.hypot(pixel_radius, focal)
    deeper = np.array((*view.surface_slope, -1.0))
    return bool(deeper @ look < edge_tilt * np.linalg.norm(deeper))


def refracted_rays(sun, gradient):
    """Return the slope of each sun-facing ray that enters the water."""
    normal = np.column_stack((-gradient, np.ones(len(gradient))))
    normal /= np.linalg.norm(normal, axis=1, keepdims=True)
    eta = 1 / WATER_IOR
    cosine = normal @ sun
    underwater = -eta * sun + normal * (
        eta * cosine - np.sqrt(1 - eta**2 * (1 - cosine**2))
    )[:, None]
    enters = (cosine > 0) & (underwater[:, 2] < -1e-3)
    return underwater[enters, :2] / -underwater[enters, 2, None], enters


def splat_rays(positions, side):
    # Bin all four weights by the same lower corner. Include cell -1
    # for the rim, with two unused outer bins for out-of-range rays.
    x, y = np.asarray(positions, dtype=float).T
    ix, iy = np.floor(x), np.floor(y)
    fx, fy = x - ix, y - iy
    stride = side + 3
    cells = ((np.clip(iy, -2, side) + 2) * stride + np.clip(ix, -2, side) + 2).astype(np.intp)
    hits = np.zeros((side, side))
    for row, wy in ((2, 1 - fy), (1, fy)):
        for column, wx in ((2, 1 - fx), (1, fx)):
            layer = np.bincount(cells, weights=wx * wy, minlength=stride**2)
            grid = layer.reshape(stride, stride)
            hits += grid[row:row + side, column:column + side]
    return hits


def ripple_gradient(axis, origin, texel, waves):
    """Evaluate the two slope fields on the regular ray lattice."""
    samples = origin + (axis[:, None] + 0.5) * texel
    east = np.outer(samples[:, 0], waves[:, 0]) + waves[:, 2]
    north = np.outer(samples[:, 1], waves[:, 1])
    east_cos, east_sin = np.cos(east), np.sin(east)
    north_cos, north_sin = np.cos(north), np.sin(north)
    # cos(east + north) is separable. Form each slope with two matrix products.
    slope_amplitudes = waves[:, :2] * waves[:, 3, None]
    return np.column_stack(
        [
            (
                north_cos @ (east_cos * amplitudes).T
                - north_sin @ (east_sin * amplitudes).T
            ).ravel()
            for amplitudes in slope_amplitudes.T
        ]
    )


def water_caustics(centre, frame, waves, sun, sun_radius):
    """Bake relative direct irradiance at increasing depths on a shared world lattice."""
    sun = np.asarray(sun)
    if sun[2] <= 0.22 or not np.any(waves[:, 3]):
        return None
    scale = frame.scale[:2]
    world_centre = frame.origin[:2] + centre * scale
    first_texel = np.floor(world_centre / TEXEL_M) - SIDE_TEXELS // 2
    origin = (first_texel * TEXEL_M - frame.origin[:2]) / scale
    texel = TEXEL_M / scale
    axis = np.arange(-RAY_PADDING_TEXELS, SIDE_TEXELS + RAY_PADDING_TEXELS)
    rays = np.column_stack([grid.ravel() for grid in np.meshgrid(axis, axis)])
    gradient = ripple_gradient(axis, origin, texel, waves)
    flat, _ = refracted_rays(sun, np.zeros((1, 2)))
    slopes, enters = refracted_rays(sun, gradient)
    rays = rays[enters]
    relative = (slopes - flat) / texel
    del gradient, slopes, enters

    # A straight ray missing the same side at both endpoints misses every layer.
    end = rays + DEPTH_LIMIT_M * relative
    keep = ((np.maximum(rays, end) >= -1) & (np.minimum(rays, end) < SIDE_TEXELS)).all(axis=1)
    rays, relative = np.asfortranarray(rays[keep]), np.asfortranarray(relative[keep])
    del end, keep
    atlas = np.ones((SIDE_TEXELS * ATLAS_SIDE,) * 2, dtype="f2")
    strength = min(1, (sun[2] - 0.22) / 0.15)
    for plane in range(1, DEPTH_LAYERS):
        depth = plane * DEPTH_STEP_M
        irradiance = splat_rays(rays + depth * relative, SIDE_TEXELS)
        # Broaden the ray bundle by the finite solar disk and texel footprint.
        width = np.hypot(0.55, 0.5 * depth * sun_radius / TEXEL_M)
        filtered = gaussian_filter(irradiance, width, mode="nearest")
        row, column = divmod(plane, ATLAS_SIDE)
        y, x = row * SIDE_TEXELS, column * SIDE_TEXELS
        atlas[y : y + SIDE_TEXELS, x : x + SIDE_TEXELS] = 1 + strength * (filtered - 1)
    return WaterCaustics(
        atlas, (*origin, *(1 / (SIDE_TEXELS * texel))),
        tuple(flat[0]),
    )
