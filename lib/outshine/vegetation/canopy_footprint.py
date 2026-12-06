"""Filtered crown area from the generated woodland roots."""

from dataclasses import dataclass

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter, map_coordinates

from outshine.vegetation.canopy_light import STAND_LIGHT_BLEND_M
from outshine.water.shore_grade import smoothstep

CROWN_FOOTPRINT_TEXEL_M = 12.0
CROWN_FOOTPRINT_FILTER_M = 9.0


@dataclass(frozen=True)
class RootedCrownCover:
    depth: np.ndarray
    support: np.ndarray
    lower: np.ndarray

    def samples(self, xy):
        """Read optical depth and the weight of the available root plan."""
        coordinates = (xy - self.lower) / CROWN_FOOTPRINT_TEXEL_M - 0.5
        rows = coordinates[..., 1]
        cols = coordinates[..., 0]
        return tuple(
            map_coordinates(field, (rows, cols), order=1, mode="constant")
            for field in (self.depth, self.support)
        )

    def subpixels(self, rows, cols, lower, pitch):
        offsets = np.array((0.25, 0.75))
        x = (cols[:, None, None] + offsets[None, None, :]) * pitch[0] + lower[0]
        y = (rows[:, None, None] + offsets[None, :, None]) * pitch[1] + lower[1]
        return self.samples(np.stack(np.broadcast_arrays(x, y), axis=-1))


def rooted_crown_cover(xy, crown_area, coverage):
    """Rasterize projected crown area in the same plane as the cover maps."""
    spacing = CROWN_FOOTPRINT_TEXEL_M
    low, high = np.asarray(coverage.bounds).reshape(2, 2)
    first = np.floor(low / spacing).astype(int) - 4
    stop = np.ceil(high / spacing).astype(int) + 4
    lower = first * spacing
    width, height = stop - first
    centres = (xy - lower) / spacing - 0.5
    indices = np.floor(centres).astype(int)
    usable = ((indices >= 0) & (indices < (width - 1, height - 1))).all(axis=1)
    x, y = indices[usable].T
    u, v = (centres[usable] - indices[usable]).T
    area = crown_area[usable] / spacing**2
    depth = np.zeros((height, width), dtype=np.float32)
    for dx, dy, weight in ((0, 0, (1 - u) * (1 - v)), (1, 0, u * (1 - v)),
                           (0, 1, (1 - u) * v), (1, 1, u * v)):
        np.add.at(depth, (y + dy, x + dx), area * weight)
    gaussian_filter(depth, CROWN_FOOTPRINT_FILTER_M / spacing, output=depth, mode="constant")

    support = np.zeros_like(depth)
    boundary = coverage.boundary
    interior = coverage.buffer(-STAND_LIGHT_BLEND_M)
    shapely.prepare(coverage)
    shapely.prepare(interior)
    x = lower[0] + (np.arange(width) + 0.5) * spacing
    y = lower[1] + (np.arange(height) + 0.5) * spacing
    for start in range(0, height, 128):
        row, col = np.nonzero(shapely.intersects_xy(coverage, x, y[start:start + 128, None]))
        row += start
        points_x, points_y = x[col], y[row]
        fringe = ~shapely.intersects_xy(interior, points_x, points_y)
        support[row, col] = 1
        distance = shapely.distance(boundary, shapely.points(points_x[fringe], points_y[fringe]))
        support[row[fringe], col[fringe]] = smoothstep(np.clip(distance / STAND_LIGHT_BLEND_M, 0, 1))
    return RootedCrownCover(depth, support, lower)
