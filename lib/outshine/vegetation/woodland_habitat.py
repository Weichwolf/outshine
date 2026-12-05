"""Potential woodland from weather and terrain on the ordinary render path."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
import shapely

from outshine.geometry.geodesy import ecef
from outshine.geometry.triangle_clip import clip_triangles
from outshine.sources.elevation import Elevation
from outshine.water.shore_grade import smoothstep
from outshine.weather.climate_normals import ClimateNormals, ClimateSample

WOODLAND_THRESHOLD = 0.56
WOODLAND_CLOSED_SCORE = 0.68
WOODLAND_SUPPORTED_SCORE = 0.65
WOODLAND_CELLS_PER_DEGREE = 1152
CORNERS = np.array([(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)])
FOOTPRINT_CORNERS = np.array(((0, 0), (1, 0), (0, 1), (1, 1)))


class WoodlandSample(NamedTuple):
    score: np.ndarray
    conifer_share: np.ndarray


def earth_pattern(points, seed, spacing):
    """Interpolated spatial variation in metres, continuous across ±180°."""
    cells = points / spacing
    lower = np.floor(cells).astype(np.int64)
    fraction = smoothstep(cells - lower)
    x, y, z = (lower[:, None, :] + CORNERS).astype(np.uint32).transpose(2, 0, 1)
    bits = (
        x * np.uint32(0x9E3779B9) ^ y * np.uint32(0x85EBCA6B)
        ^ z * np.uint32(0xC2B2AE35) ^ np.uint32(seed & 0xFFFFFFFF)
    )
    bits = (bits ^ (bits >> 16)) * np.uint32(0x7FEB352D)
    bits = (bits ^ (bits >> 15)) * np.uint32(0x846CA68B)
    weight = np.where(CORNERS, fraction[:, None, :], 1 - fraction[:, None, :]).prod(axis=-1)
    return np.sum(weight * ((bits ^ (bits >> 16)) / 2**32), axis=1)


def conifer_share(climate: ClimateSample):
    # Cool summer climates favour needles, including dry temperate forests.
    dry = smoothstep(np.clip((0.72 - climate.annual_balance) / 0.32, 0, 1))
    return smoothstep(np.clip((20 + 8 * dry - climate.warmest_temperature) / 10, 0, 1))


def woodland_establishment(score):
    """Relative mature stem density from the treeline to a stocked stand."""
    return smoothstep(np.clip(
        (score - WOODLAND_THRESHOLD) / (WOODLAND_CLOSED_SCORE - WOODLAND_THRESHOLD), 0, 1,
    ))


def woodland_stocking(latitude, longitude, seed, needle_share):
    """Persistent opening and cohort structure inside the potential stand."""
    earth = ecef(latitude, (longitude + 180) % 360 - 180, 0)
    gap = earth_pattern(earth, seed ^ 0x5A32, 82.0)
    neighbourhood = earth_pattern(earth, seed ^ 0xA43D, 210.0)
    thinning = smoothstep(np.clip((0.70 * gap + 0.30 * neighbourhood - 0.47) / 0.25, 0, 1))
    gap_depth = 0.48 + 0.38 * needle_share
    return 1 - gap_depth * thinning


@dataclass(frozen=True, slots=True)
class WoodlandHabitat:
    elevation: Elevation
    climate: ClimateNormals
    seed: int
    water_at: Callable[[np.ndarray, np.ndarray], np.ndarray] | None = None

    def sample(self, latitude, longitude):
        latitude, longitude = np.broadcast_arrays(latitude, longitude)
        shape = latitude.shape
        lat = latitude.ravel()
        lon = (longitude.ravel() + 180) % 360 - 180
        distance = 140.0
        north = distance / 111132.0
        east = distance / (111319.49 * np.maximum(0.05, np.cos(np.deg2rad(lat))))
        positions_lat = lat[:, None] + north * np.array([0, 0, 0, -1, 1])
        positions_lon = lon[:, None] + east[:, None] * np.array([0, -1, 1, 0, 0])
        heights, _ = self.elevation.sample_with_zoom(
            np.clip(positions_lat, -85.05, 85.05),
            np.maximum((positions_lon + 180) % 360 - 180, np.nextafter(-180.0, 0)),
            allow_missing=True,
        )
        height = heights[:, 0]
        around = np.where(np.isfinite(heights[:, 1:]), heights[:, 1:], height[:, None])
        relief = np.ptp(around, axis=1)
        east_grade, north_grade = (around[:, 1::2] - around[:, ::2]).T / (2 * distance)
        grade = np.hypot(east_grade, north_grade)
        hollow = np.nan_to_num(np.clip((around.mean(axis=1) - height) / 15.0, -1.0, 1.0))
        solar_exposure = np.nan_to_num(np.clip(north_grade / 0.3, -1, 1) * np.sin(np.deg2rad(lat)))
        rooting = 1 - smoothstep(np.clip((grade - 0.42) / 0.52, 0, 1))

        rooted = np.nan_to_num(rooting)
        normals = self.climate.root_zone(
            lat, lon, 7,
            elevation_m=height,
            capacity_mm=56 + 69 * rooted + 200 * rooted**2,
            infiltration=1 + 0.18 * hollow,
            exposure=1 + 0.23 * solar_exposure,
        )
        thermal = smoothstep(np.clip((normals.growing_temperature - 6.0) / 2.4, 0, 1))
        thermal *= smoothstep(np.clip((normals.thermal_days - 65.0) / 45.0, 0, 1))
        moisture = 1 - smoothstep(np.clip((normals.water.deficit_mm - 380.0) / 330.0, 0, 1))
        moisture *= 1 - smoothstep(np.clip(
            (normals.water.deficit_fraction - 0.50) / 0.28, 0, 1,
        ))
        # Summer stress can limit closure without forbidding woodland.
        # Require both growing-season uptake and a viable share of demand.
        uptake = smoothstep(np.clip((normals.water.growing_use_mm - 180.0) / 190.0, 0, 1))
        supply = smoothstep(np.clip((0.78 - normals.water.deficit_fraction) / 0.22, 0, 1))
        moisture = np.maximum(moisture, np.minimum(uptake, supply))
        earth = ecef(lat, lon, 0)
        landscape = earth_pattern(earth, self.seed ^ 0xF269, 1350.0)
        patches = earth_pattern(earth, self.seed ^ 0x7305, 260.0)
        variation = 0.20 + 0.82 * landscape + 0.29 * patches + 0.14 * np.clip(relief / 32, 0, 1)
        capacity = thermal * moisture * rooting
        # Landscape noise can shape marginal woodland. On favourable sites,
        # retain enough stems for a stand and let crown spacing create gaps.
        support = smoothstep(np.clip((capacity - 0.68) / 0.30, 0, 1))
        score = np.maximum(capacity * variation, WOODLAND_SUPPORTED_SCORE * support)
        land = np.isfinite(height)
        if self.water_at is not None:
            land &= ~self.water_at(lat, lon)
        climate = self.climate.sample(lat, lon, elevation_m=height)
        needles = np.where(land, conifer_share(climate), 0)
        return WoodlandSample(np.where(land, score, 0).reshape(shape), needles.reshape(shape))

    def establishment(self, source, xy):
        density = np.empty(len(xy))
        for start in range(0, len(xy), 16384):
            batch = slice(start, start + 16384)
            lon, lat = (xy[batch] / source.metres + [source.lon, source.lat]).T
            sample = self.sample(lat, lon)
            density[batch] = woodland_establishment(sample.score) * woodland_stocking(
                lat, lon, self.seed, sample.conifer_share,
            )
        return density

    def grid_establishment(self, source, xy):
        """Interpolate the same geographic grid used by the woodland footprint."""
        cells = (xy / source.metres + [source.lon, source.lat]) * WOODLAND_CELLS_PER_DEGREE
        lower = np.floor(cells).astype(np.int64)
        x, y = (cells - lower).T
        vertices, inverse = np.unique(
            (lower[:, None, :] + FOOTPRINT_CORNERS).reshape(-1, 2), axis=0, return_inverse=True,
        )
        lon, lat = vertices.T / WOODLAND_CELLS_PER_DEGREE
        sample = self.sample(lat, lon)
        weights = np.column_stack((
            1 - np.maximum(x, y), np.maximum(x - y, 0), np.maximum(y - x, 0), np.minimum(x, y),
        ))
        cells = inverse.reshape(-1, 4)
        score = (weights * sample.score[cells]).sum(axis=1)
        needles = (weights * sample.conifer_share[cells]).sum(axis=1)
        longitude, latitude = (xy / source.metres + [source.lon, source.lat]).T
        return woodland_establishment(score) * woodland_stocking(latitude, longitude, self.seed, needles)

    def footprint(self, source, reach):
        origin = np.array([source.lon, source.lat])
        delta = reach / source.metres
        lower = np.floor((origin - delta) * WOODLAND_CELLS_PER_DEGREE).astype(int)
        upper = np.ceil((origin + delta) * WOODLAND_CELLS_PER_DEGREE).astype(int)
        axes = [
            np.arange(lo, hi + 1) / WOODLAND_CELLS_PER_DEGREE
            for lo, hi in zip(lower, upper, strict=True)
        ]
        lon, lat = np.meshgrid(*axes)
        score = self.sample(lat, lon).score.ravel() - WOODLAND_THRESHOLD
        extent = shapely.box(-reach, -reach, reach, reach)
        if (score >= 0).all():
            return extent
        if not (score >= 0).any():
            return shapely.Polygon()
        xy = np.column_stack((lon.ravel(), lat.ravel()))
        xy = (xy - origin) * source.metres
        width = lon.shape[1]
        sw = np.arange(lon.size).reshape(lon.shape)[:-1, :-1].ravel()
        triangles = np.concatenate((
            np.column_stack((sw, sw + 1, sw + width + 1)),
            np.column_stack((sw, sw + width + 1, sw + width)),
        ))
        vertices, faces = clip_triangles(xy, triangles, score)
        footprint = shapely.union_all(shapely.polygons(vertices[faces]), grid_size=0.001)
        return footprint.intersection(extent)
