"""Estimate exposed quartz sandstone on the fitted terrain."""

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import map_coordinates

SANDSTONE_UNIT = "GA-1M:Lshe"
SANDSTONE_DETAIL = "bedded quartz sandstone"
SANDSTONE_BLOCK = "sandstone block"
FRACTURED_SANDSTONE_DETAIL = "fractured sandstone"
BEDDED_SANDSTONE_DETAILS = (SANDSTONE_DETAIL, FRACTURED_SANDSTONE_DETAIL)
SANDSTONE_SURFACES = {
    name: f"{name} with sandstone"
    for name in (
        "ground",
        "regional soil",
        "forest floor",
        "grass",
        "regional wood",
        "scrub",
        "bare rock",
        "scree",
    )
}
SANDSTONE_BLENDS = dict.fromkeys(SANDSTONE_SURFACES.values(), SANDSTONE_DETAIL)
SLOPE_PROBE_M = 4.0
GEOLOGY_PROBE_M = 12.0
EXPOSURE_REACH_M = 2500.0
BEDDING_ANGULAR = 2 * np.pi / np.array((17.73, 31.79))
BEDDING_AMPLITUDE_M = np.array((0.98, 1.17))


def bedding_phase(datum):
    return np.remainder(datum * BEDDING_ANGULAR, 2 * np.pi)


@dataclass(frozen=True, slots=True)
class SandstoneExposure:
    weights: np.ndarray
    centre: np.ndarray
    pitch: np.ndarray

    def sample(self, xy):
        col, row = ((xy - self.centre) / self.pitch).T
        return map_coordinates(self.weights, (row, col), order=1, mode="grid-constant")


def mapped_sandstone(atlas, source):
    if atlas is None or SANDSTONE_UNIT not in atlas.geology_indices:
        return False
    record = atlas.manifest["sources"].get("kakadu_geology")
    if record is None:
        return False
    bounds = record["bounds_wgs84"]
    origin = np.array((source.lon, source.lat))
    border = EXPOSURE_REACH_M / source.metres
    return np.all(origin + border >= bounds[:2]) and np.all(
        origin - border <= bounds[2:]
    )


def sandstone_weights(atlas, source, dem, vertices):
    coordinates = np.asarray(vertices)[:, :2] / source.metres + [source.lon, source.lat]
    lon, lat = coordinates.T
    cover, _ = atlas.land_cells(lat, lon)
    # Leave water, wetlands, settlements and snow to their mapped surface materials.
    support = np.isin(cover, (10, 20, 30, 60))
    weight = np.zeros(len(vertices), dtype="f4")
    if not support.any():
        return weight
    offsets = np.array(((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)))
    lon, lat = (
        coordinates[support, None, :] + offsets * (GEOLOGY_PROBE_M / source.metres)
    ).transpose(2, 0, 1)
    footprint = atlas.geology_cells(lat, lon) == atlas.geology_indices[SANDSTONE_UNIT]
    confidence = (footprint[:, 0] * 2 + footprint[:, 1:].sum(axis=1)) / 6
    exposed = np.flatnonzero(support)[confidence > 0]
    if not len(exposed):
        return weight
    lon, lat = (
        coordinates[exposed, None, :] + offsets[1:] * (SLOPE_PROBE_M / source.metres)
    ).transpose(2, 0, 1)
    heights, _ = dem.sample_with_zoom(lat, lon, allow_missing=True)
    grade = np.hypot(heights[:, 1] - heights[:, 0], heights[:, 3] - heights[:, 2])
    grade = np.nan_to_num(grade) / (2 * SLOPE_PROBE_M)
    steep = np.clip((grade - 0.18) / 0.46, 0, 1)
    bare = np.where(cover[exposed] == 60, 0.88, 0.0)
    weight[exposed] = confidence[confidence > 0] * np.maximum(steep, bare)
    return weight
