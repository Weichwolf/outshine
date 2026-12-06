"""Continuous crown area and height from the generated woodland roots."""

from dataclasses import dataclass
from math import pi, sqrt

import numpy as np
import shapely
from scipy.spatial import cKDTree

from outshine.vegetation.canopy_light import STAND_LIGHT_BLEND_M
from outshine.water.shore_grade import smoothstep

CROWN_ENVELOPE_TEXEL_M = 6.0
# Preserve the variance of the earlier splat, blur and interpolation.
# The envelope still has a final interpolation in the renderer.
CROWN_FOOTPRINT_RADIUS_M = sqrt(8 * (9.0**2 + 12.0**2 / 3))
CROWN_ENVELOPE_RADIUS_M = sqrt(8 * (3.0**2 + CROWN_ENVELOPE_TEXEL_M**2 / 6))
CROWN_QUERY_BATCH = 8192


class CrownPlan:
    """Reuse one spatial index for crown cover and height."""

    def __init__(self, xy, area):
        self.roots = cKDTree(xy)
        self.area = np.asarray(area)

    def moments(self, points, radius, height=None):
        """Integrate projected area with a normalized compact radial kernel."""
        depth = np.zeros(len(points))
        area_height = np.zeros_like(depth) if height is not None else None
        if not self.roots.n:
            return depth, area_height
        lower, upper = self.roots.mins - radius, self.roots.maxes + radius
        nearby = np.flatnonzero(np.all((points >= lower) & (points <= upper), axis=1))
        normalization = 3 / (pi * radius**2)
        for start in range(0, len(nearby), CROWN_QUERY_BATCH):
            rows = nearby[start:start + CROWN_QUERY_BATCH]
            pairs = cKDTree(points[rows]).sparse_distance_matrix(self.roots, radius, output_type="coo_matrix")
            weight = self.area[pairs.col] * normalization * (1 - (pairs.data / radius)**2)**2
            depth[rows] = np.bincount(pairs.row, weights=weight, minlength=len(rows))
            if area_height is not None:
                area_height[rows] = np.bincount(pairs.row, weights=weight * height[pairs.col], minlength=len(rows))
        return depth, area_height

    def cover(self, coverage):
        return RootedCrownCover(self, CrownSupport(coverage))

    def envelope(self, height, coverage):
        spacing = CROWN_ENVELOPE_TEXEL_M
        low, high = np.asarray(coverage.bounds).reshape(2, 2)
        first = np.floor(low / spacing).astype(int) - 4
        stop = np.ceil(high / spacing).astype(int) + 4
        lower = first * spacing
        size = stop - first
        x, y = [origin + (np.arange(n) + 0.5) * spacing for origin, n in zip(lower, size, strict=True)]
        support = CrownSupport(coverage)
        occupied_height = np.zeros(tuple(size[::-1]), dtype=np.float32)
        weights = np.zeros_like(occupied_height)
        for start in range(0, len(y), 128):
            yy = y[start:start + 128]
            points = np.column_stack((np.tile(x, len(yy)), np.repeat(yy, len(x))))
            depth, area_height = self.moments(points, CROWN_ENVELOPE_RADIUS_M, height)
            mean_height = np.divide(area_height, depth, out=np.zeros_like(depth), where=depth > 0)
            rows = slice(start, start + len(yy))
            occupied_height[rows] = (-np.expm1(-depth) * mean_height).reshape(len(yy), len(x))
            weights[rows] = support.weights(points).reshape(len(yy), len(x))
        return CrownEnvelope(occupied_height, weights, (*lower, *(1 / (spacing * size))))


class CrownSupport:
    def __init__(self, coverage):
        self.coverage = coverage
        self.boundary = coverage.boundary
        self.interior = coverage.buffer(-STAND_LIGHT_BLEND_M)
        shapely.prepare(self.coverage)
        shapely.prepare(self.interior)

    def weights(self, points):
        x, y = points.T
        covered = shapely.intersects_xy(self.coverage, x, y)
        fringe = covered & ~shapely.intersects_xy(self.interior, x, y)
        result = covered.astype(np.float32)
        distance = shapely.distance(self.boundary, shapely.points(points[fringe]))
        result[fringe] = smoothstep(np.clip(distance / STAND_LIGHT_BLEND_M, 0, 1))
        return result


@dataclass(frozen=True)
class RootedCrownCover:
    plan: CrownPlan
    support: CrownSupport

    def samples(self, xy):
        """Read optical depth and the weight of the available root plan."""
        shape = xy.shape[:-1]
        points = xy.reshape(-1, 2)
        weight = self.support.weights(points)
        valid = weight > 0
        depth = np.zeros(len(points))
        depth[valid], _ = self.plan.moments(points[valid], CROWN_FOOTPRINT_RADIUS_M)
        return depth.reshape(shape), weight.reshape(shape)

    def subpixels(self, rows, cols, lower, pitch):
        offsets = np.array((0.25, 0.75))
        x = (cols[:, None, None] + offsets[None, None, :]) * pitch[0] + lower[0]
        y = (rows[:, None, None] + offsets[None, :, None]) * pitch[1] + lower[1]
        return self.samples(np.stack(np.broadcast_arrays(x, y), axis=-1))


@dataclass(frozen=True)
class CrownEnvelope:
    height: np.ndarray
    support: np.ndarray
    transform: tuple[float, float, float, float]
