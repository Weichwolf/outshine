"""A bounded, coast-connected water film on solved sandy ground."""

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import shapely
from scipy.ndimage import binary_propagation

from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import coast_feet, segment_index, smoothstep
from outshine.water.water_surface import WaterBody

FILM_DEPTH_M = 0.018
FILM_REFLECTION_TOLERANCE_M = 0.36


@dataclass(frozen=True, slots=True)
class SwashProfile:
    runup_m: float
    reach_m: float
    period_s: float

    @classmethod
    def from_recipe(cls, row):
        return cls(row["runup_m"], row["reach_m"], row["period_s"])

    def __post_init__(self):
        if not (
            0 < self.runup_m <= 1.5
            and 0 < self.reach_m <= 24
            and 1 <= self.period_s <= 30
        ):
            raise ValueError("expected bounded sandy beach runup, reach and period")


@dataclass(frozen=True, slots=True)
class ShoreSwash:
    profile: SwashProfile
    body: WaterBody
    contact: shapely.Geometry
    sand: shapely.Geometry
    height: Callable[[np.ndarray], np.ndarray]
    seconds: float

    def coverage(self, source, xy, indices, shape, texel_m, seed):
        """Build a film on sand reachable from the current wet boundary."""
        points = shapely.points(xy)
        dry = shapely.intersects_xy(self.sand, *xy.T) & ~shapely.intersects_xy(
            self.body.footprint, *xy.T
        )
        selected = np.flatnonzero(dry)
        edges, _ = segment_index((self.contact,))
        if not len(edges):
            return np.zeros(len(xy))
        links, distance = edges.query_nearest(
            points[dry], max_distance=self.profile.reach_m,
            all_matches=False, return_distance=True,
        )
        rows = selected[links[0]]
        if not len(rows):
            return np.zeros(len(xy))
        feet = coast_feet(edges.geometries[links[1]], points[rows])
        along = patch_density(source, shapely.get_coordinates(feet), seed, scale=4.5)
        phase = 2 * np.pi * self.seconds / self.profile.period_s
        pulse = (0.5 + 0.5 * np.cos(phase + 1.2 * (along - 0.5))) ** 1.5
        group = 0.88 + 0.12 * np.cos((np.sqrt(2) - 1) * phase + 1.5 * (along - 0.5))
        head = self.profile.runup_m * (pulse * group - distance / self.profile.reach_m)
        height = self.height(xy[rows])
        rise = height - self.body.heights(source, xy[rows])
        depth = np.where(np.isfinite(rise), head - np.maximum(rise, 0), 0)
        mask = np.zeros(shape, dtype=bool)
        mask.flat[indices[rows]] = depth > 0
        starts = np.zeros_like(mask)
        starts.flat[indices[rows]] = (depth > 0) & (distance <= 1.5 * texel_m)
        wet = binary_propagation(starts, mask=mask)
        result = np.zeros(len(xy))
        result[rows] = smoothstep(np.clip(depth / FILM_DEPTH_M, 0, 1)) * wet.flat[indices[rows]]
        return result
