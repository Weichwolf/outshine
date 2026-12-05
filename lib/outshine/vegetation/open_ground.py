"""Shared procedural abundance and seasonal composition on open terrain."""

from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
import shapely

from outshine.vegetation.grass_season import sward_fields
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

OPEN_ROOTS_M2 = 30.0
OPEN_GROUND_REACH_M = 80.0
FULL_GEOMETRY_REACH_M = 24.0
GRASS_OPTICAL_AREA_M2 = 0.045
HERB_OPTICAL_AREA_M2 = 0.048
SLOPE_PROBE_M = 7.0
GROUND_PROBES = SLOPE_PROBE_M * np.array(((-1, 0), (1, 0), (0, -1), (0, 1)))


class OpenGroundSample(NamedTuple):
    abundance: np.ndarray
    straw: np.ndarray
    herbs: np.ndarray
    elevation: np.ndarray


def open_ground_geometry_share(distance):
    fade = (OPEN_GROUND_REACH_M - distance) / (OPEN_GROUND_REACH_M - FULL_GEOMETRY_REACH_M)
    return smoothstep(np.clip(fade, 0, 1))


@dataclass(frozen=True, slots=True)
class OpenGroundHabitat:
    source: object
    height_at: object
    water: shapely.Geometry
    seed: int
    season_month: float

    def sample(self, xy):
        _, latitude = (np.array([self.source.lon, self.source.lat]) + xy / self.source.metres).T
        height = self.height_at(xy)
        probes = xy[:, None] + GROUND_PROBES
        around = self.height_at(probes.reshape(-1, 2)).reshape(-1, len(GROUND_PROBES))
        around = np.where(np.isfinite(around), around, height[:, None])
        east = around[:, 1] - around[:, 0]
        north = around[:, 3] - around[:, 2]
        grade = np.hypot(east, north) / (2 * SLOPE_PROBE_M)
        hollow = np.clip((around.mean(axis=1) - height) / 2.4, -1, 1)
        dry_belt = np.exp(-((np.abs(latitude) - 29) / 9.1) ** 2)
        moisture = 0.76 - 0.87 * dry_belt + np.nan_to_num(hollow) * 0.15
        if not self.water.is_empty:
            distance = shapely.distance(self.water, shapely.points(xy))
            moisture += 0.24 * (1 - smoothstep(np.clip(distance / 34, 0, 1)))
        else:
            distance = np.full(len(xy), np.inf)
        growth = smoothstep(np.clip((moisture - 0.13) / 0.53, 0, 1))
        elevation = np.nan_to_num(height) + self.source.datum
        warmth = 29 - 0.39 * np.abs(latitude) - 0.006 * elevation
        growing_capacity = smoothstep(np.clip((warmth + 6) / 12, 0, 1))
        land = np.isfinite(height) & (distance > 0)
        rootable = 1 - smoothstep(np.clip((grade - 0.29) / 0.72, 0, 1))
        winter_phase = np.where(latitude < 0, 6, 0)
        winter = (1 + np.cos(np.pi * (self.season_month - 1.8 - winter_phase) / 6)) / 2
        cure = np.clip(0.12 + 0.58 * (1 - growth) + 0.67 * winter**0.8 * (1 - dry_belt), 0, 1)
        sward, straw = sward_fields(self.source, xy, self.seed, cure)
        herbs = (0.08 + 0.27 * patch_density(self.source, xy, self.seed ^ 0xECAA, scale=1.15))
        herbs *= 0.45 + 0.55 * growth
        abundance = np.where(land, growth * growing_capacity * rootable * sward, 0.0)
        return OpenGroundSample(abundance, straw, herbs, height)
