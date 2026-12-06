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

    def envelope(self, height, coverage, *, floor=None):
        spacing = CROWN_ENVELOPE_TEXEL_M
        low, high = np.asarray(coverage.bounds).reshape(2, 2)
        first = np.floor(low / spacing).astype(int) - 4
        stop = np.ceil(high / spacing).astype(int) + 4
        lower = first * spacing
        size = stop - first
        return CrownEnvelope(
            self, np.asarray(height), CrownSupport(coverage),
            tuple(size[::-1]), (*lower, *(1 / (spacing * size))), floor,
        )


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

    def weighted(self, fraction):
        include = fraction > 0
        return RootedCrownCover(
            CrownPlan(self.plan.roots.data[include], self.plan.area[include] * fraction[include]), self.support,
        )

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
    plan: CrownPlan
    crown_height: np.ndarray
    support: CrownSupport
    shape: tuple[int, int]
    transform: tuple[float, float, float, float]
    floor: "CrownFloor | None" = None

    def points(self, rows, cols, subdivisions):
        """Texel-centred metric points, including offsets into the halo."""
        pitch = CROWN_ENVELOPE_TEXEL_M / subdivisions
        x = self.transform[0] + (np.arange(cols.start * subdivisions, cols.stop * subdivisions) + 0.5) * pitch
        y = self.transform[1] + (np.arange(rows.start * subdivisions, rows.stop * subdivisions) + 0.5) * pitch
        return np.stack(np.meshgrid(x, y), axis=-1)

    def height(self, points):
        depth, area_height = self.plan.moments(
            points.reshape(-1, 2), CROWN_ENVELOPE_RADIUS_M, self.crown_height,
        )
        mean_height = np.divide(area_height, depth, out=np.zeros_like(depth), where=depth > 0)
        return (-np.expm1(-depth) * mean_height).astype(np.float32).reshape(points.shape[:-1])

    def weights(self, points):
        return self.support.weights(points.reshape(-1, 2)).reshape(points.shape[:-1])


@dataclass(frozen=True)
class CrownFloor:
    """Optical area left to the material and the grade at each crown root."""

    unresolved_area: np.ndarray
    grade: np.ndarray


def omitted_crown_roots(xy, crown_sites):
    """Match the float32 root coordinates used by regional crown placements."""
    if not crown_sites:
        return np.ones(len(xy), dtype=bool)

    def keys(positions):
        return np.ascontiguousarray(positions[:, :2], dtype=np.float32).view(np.uint64).ravel()

    drawn = np.concatenate([keys(placements) for _, placements in crown_sites])
    return ~np.isin(keys(xy), drawn)
