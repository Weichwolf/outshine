"""Shared procedural abundance and seasonal composition on open terrain."""

from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
import shapely

from outshine.vegetation.grass_season import sward_fields
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep
from outshine.weather.climate_normals import ClimateNormals

OPEN_ROOTS_M2 = 30.0
OPEN_GROUND_REACH_M = 80.0
FULL_GEOMETRY_REACH_M = 24.0
GRASS_OPTICAL_AREA_M2 = 0.045
HERB_OPTICAL_AREA_M2 = 0.048
OPEN_GROUND_SOIL_SUPPORTS = frozenset(("grass", "meadow", "scrub"))
SLOPE_PROBE_M = 7.0
LANDFORM_PROBE_M = 76.0
GROUND_DIRECTIONS = np.array(((-1, 0), (1, 0), (0, -1), (0, 1)))
GROUND_PROBES = np.concatenate((
    SLOPE_PROBE_M * GROUND_DIRECTIONS, LANDFORM_PROBE_M * GROUND_DIRECTIONS,
))


class OpenGroundSample(NamedTuple):
    abundance: np.ndarray
    straw: np.ndarray
    herbs: np.ndarray
    turf: np.ndarray
    elevation: np.ndarray


def open_ground_geometry_share(distance):
    fade = (OPEN_GROUND_REACH_M - distance) / (OPEN_GROUND_REACH_M - FULL_GEOMETRY_REACH_M)
    return smoothstep(np.clip(fade, 0, 1))


def open_ground_stature(abundance):
    return 0.82 + 0.48 * abundance


@dataclass(frozen=True, slots=True)
class OpenGroundHabitat:
    source: object
    height_at: object
    water: shapely.Geometry
    seed: int
    season_month: float
    climate: ClimateNormals | None = None

    def sample(self, xy):
        longitude, latitude = (
            np.array([self.source.lon, self.source.lat]) + xy / self.source.metres
        ).T
        height = self.height_at(xy)
        probes = xy[:, None] + GROUND_PROBES
        around = self.height_at(probes.reshape(-1, 2)).reshape(-1, len(GROUND_PROBES))
        around = np.where(np.isfinite(around), around, height[:, None])
        local = around[:, :4]
        east, north = (local[:, 1::2] - local[:, ::2]).T / (2 * SLOPE_PROBE_M)
        grade = np.hypot(east, north)
        hollow = np.nan_to_num(np.clip((local.mean(axis=1) - height) / 2.4, -1, 1))
        shelter = np.nan_to_num(np.clip((around[:, 4:].mean(axis=1) - height) / 4.0, -1, 1))
        solar_exposure = np.clip(north / 0.3, -1, 1) * np.sin(np.deg2rad(latitude))
        solar_exposure = np.nan_to_num(solar_exposure)

        # Vary unresolved soil retention at patch and stand scales.
        patch = patch_density(self.source, xy, self.seed ^ 0x83D7, scale=6.1)
        stand = patch_density(self.source, xy, self.seed ^ 0x24B7, scale=22)
        retention = 0.32 * patch + 0.68 * stand - 0.5
        establishment = 0.58 + 0.92 * retention + 0.30 * shelter + 0.07 * hollow
        establishment -= 0.17 * solar_exposure
        occupancy = smoothstep(np.clip((establishment - 0.28) / 0.53, 0, 1))

        elevation = np.nan_to_num(height) + self.source.datum
        warmth = 29 - 0.39 * np.abs(latitude) - 0.006 * elevation
        if self.climate is None:
            dry_belt = np.exp(-((np.abs(latitude) - 29) / 9.1) ** 2)
            moisture = 0.76 - 0.87 * dry_belt
            winter_phase = np.where(latitude < 0, 6, 0)
            winter = (1 + np.cos(np.pi * (self.season_month - 1.8 - winter_phase) / 6)) / 2
            dormant = winter**0.8 * (1 - dry_belt)
            seasonal_dryness = 0.0
        else:
            normals = self.climate.sample(latitude, longitude, self.season_month)
            moisture = 0.86 * smoothstep(np.clip((normals.annual_balance - 0.11) / 0.71, 0, 1))
            warmth = np.minimum(warmth, normals.warmest_temperature)
            dormant = 1 - smoothstep(np.clip((normals.seasonal_temperature - 1.5) / 13.5, 0, 1))
            seasonal_dryness = 1 - smoothstep(np.clip((normals.seasonal_balance - 0.22) / 0.68, 0, 1))
        moisture += 0.09 * hollow + 0.12 * shelter
        moisture += 0.11 * retention - 0.08 * solar_exposure
        if not self.water.is_empty:
            distance = shapely.distance(self.water, shapely.points(xy))
            moisture += 0.24 * (1 - smoothstep(np.clip(distance / 34, 0, 1)))
        else:
            distance = np.full(len(xy), np.inf)
        growth = smoothstep(np.clip((moisture - 0.13) / 0.53, 0, 1))
        growing_capacity = smoothstep(np.clip((warmth + 6) / 12, 0, 1))
        land = np.isfinite(height) & (distance > 0)
        rootable = 1 - smoothstep(np.clip((grade - 0.29) / 0.72, 0, 1))
        cure = 0.12 + 0.58 * (1 - growth) + 0.67 * dormant + 0.26 * seasonal_dryness
        cure = np.clip(cure + 0.25 * (0.60 - occupancy) + 0.10 * solar_exposure, 0, 1)
        sward, straw = sward_fields(self.source, xy, self.seed, cure)
        herbs = 0.07 + 0.23 * patch_density(self.source, xy, self.seed ^ 0xECAA, scale=1.15)
        herbs = growth * (herbs + 0.17 * (1 - occupancy)) + (1 - growth) * herbs * 0.45
        rooting = np.where(land, growing_capacity * rootable, 0.0)
        abundance = rooting * growth * np.minimum(sward * (0.20 + 1.47 * occupancy), 1)
        # Established low foliage can close over the soil before tall shoots fill in.
        turf = rooting * np.sqrt(growth) * (0.22 + 0.78 * occupancy)
        return OpenGroundSample(abundance, straw, herbs, turf, height)
