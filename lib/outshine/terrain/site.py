"""Metric terrain observations at a geographic site, independent of the view."""

from typing import NamedTuple

import numpy as np

from outshine.geometry.geodesy import metres_at
from outshine.sources.tiles import MERCATOR_LATITUDE_LIMIT

DIRECTIONS = np.array(((-1, 0), (1, 0), (0, -1), (0, 1)))


class TerrainSite(NamedTuple):
    height: np.ndarray
    grade: np.ndarray
    solar_exposure: np.ndarray
    hollow_m: np.ndarray
    shelter_m: np.ndarray
    relief_m: np.ndarray


def sample_site(height_at, latitude, longitude, slope_m, *, landform_m=None):
    """Probe slope and relative elevation using the site's local metric scale."""
    offsets = np.vstack((np.zeros((1, 2)), slope_m * DIRECTIONS))
    if landform_m is not None:
        offsets = np.vstack((offsets, landform_m * DIRECTIONS))
    east, north = metres_at(latitude)
    lat = latitude[:, None] + offsets[:, 1] / north[:, None]
    lon = longitude[:, None] + offsets[:, 0] / east[:, None]
    lon = np.maximum((lon + 180) % 360 - 180, np.nextafter(-180.0, 0.0))
    limit = np.nextafter(MERCATOR_LATITUDE_LIMIT, 0.0)
    heights = np.where(np.abs(lat) <= limit, height_at(np.clip(lat, -limit, limit), lon), np.nan)
    height = heights[:, 0]
    local = heights[:, 1:5]
    available = np.isfinite(local)
    filled = np.where(available, local, height[:, None])
    # At a sampling boundary, retain the one-sided derivative if available.
    span = slope_m * (available[:, 1::2].astype(int) + available[:, ::2])
    rise = filled[:, 1::2] - filled[:, ::2]
    east_grade, north_grade = np.divide(rise, span, out=np.zeros_like(rise), where=span > 0).T
    exposure = np.clip(north_grade / 0.3, -1, 1) * np.sin(np.deg2rad(latitude))
    hollow = filled.mean(axis=1) - height
    shelter = hollow
    if landform_m is not None:
        broad = heights[:, 5:]
        broad = np.where(np.isfinite(broad), broad, height[:, None])
        shelter = broad.mean(axis=1) - height
    return TerrainSite(
        height, np.hypot(east_grade, north_grade), np.nan_to_num(exposure),
        np.nan_to_num(hollow), np.nan_to_num(shelter), np.nan_to_num(np.ptp(filled, axis=1)),
    )
