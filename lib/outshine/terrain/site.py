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


def _probe_heights(height_at, latitude, longitude, offsets):
    large = len(latitude) >= 1024 and latitude.dtype == longitude.dtype == np.float64
    # In regular fields the metric scale and all north/south offsets are
    # constant along a parallel. Keep only complete runs of equal latitudes.
    repeats = None
    if large and np.count_nonzero(np.diff(latitude[:128])) < 32:
        starts = np.r_[0, np.flatnonzero(latitude[1:] != latitude[:-1]) + 1]
        if len(starts) * 2 < len(latitude):
            repeats = np.diff(np.r_[starts, len(latitude)])
            latitude = latitude[starts]
    east, north = metres_at(latitude)

    def wrap(values):
        shifted = values + 180
        if not (large and shifted.min() >= 0 and shifted.max() < 360):
            shifted %= 360
        return np.maximum(shifted - 180, np.nextafter(-180.0, 0.0))

    if large:
        # Cardinal neighbours move along one axis. Wrap the unchanged
        # longitude just once for the centre and both north/south pairs.
        lat = np.empty((len(latitude), len(offsets)))
        lon = np.empty((len(longitude), len(offsets)))
        if repeats is not None:
            east = np.repeat(east, repeats)
        centre = wrap(longitude)
        for col, (dx, dy) in enumerate(offsets):
            lat[:, col] = latitude + dy / north if dy else latitude
            lon[:, col] = wrap(longitude + dx / east) if dx else centre
    else:
        lat = latitude[:, None] + offsets[:, 1] / north[:, None]
        lon = wrap(longitude[:, None] + offsets[:, 0] / east[:, None])
    limit = np.nextafter(MERCATOR_LATITUDE_LIMIT, 0.0)
    covered = np.abs(lat) <= limit
    if repeats is not None:
        lat = np.repeat(lat, repeats, axis=0)
    if large and covered.all():
        return height_at(lat, lon)
    if repeats is not None:
        covered = np.repeat(covered, repeats, axis=0)
    return np.where(covered, height_at(np.clip(lat, -limit, limit), lon), np.nan)


def _local_slope(heights, slope_m):
    height = heights[:, 0]
    local = heights[:, 1:5]
    available = np.isfinite(local)
    filled = np.where(available, local, height[:, None])
    # At a sampling boundary, retain the one-sided derivative if available.
    span = slope_m * (available[:, 1::2].astype(int) + available[:, ::2])
    rise = filled[:, 1::2] - filled[:, ::2]
    east_grade, north_grade = np.divide(rise, span, out=np.zeros_like(rise), where=span > 0).T
    return filled, east_grade, north_grade


def sample_grade(height_at, latitude, longitude, slope_m):
    """Read only the centre and four neighbours for a slope decision."""
    offsets = np.vstack((np.zeros((1, 2)), slope_m * DIRECTIONS))
    heights = _probe_heights(height_at, latitude, longitude, offsets)
    filled, east, north = _local_slope(heights, slope_m)
    height = heights[:, 0]
    return height, np.hypot(east, north), np.nan_to_num(filled.mean(axis=1) - height)


def _shelter(broad, height):
    broad = np.where(np.isfinite(broad), broad, height[:, None])
    return np.nan_to_num(broad.mean(axis=1) - height)


def sample_shelter(height_at, latitude, longitude, height, landform_m):
    """Read the broad neighbours of an already sampled centre."""
    broad = _probe_heights(height_at, latitude, longitude, landform_m * DIRECTIONS)
    return _shelter(broad, height)


def sample_site(height_at, latitude, longitude, slope_m, *, landform_m=None):
    """Probe slope and relative elevation using the site's local metric scale."""
    offsets = np.vstack((np.zeros((1, 2)), slope_m * DIRECTIONS))
    if landform_m is not None:
        offsets = np.vstack((offsets, landform_m * DIRECTIONS))
    heights = _probe_heights(height_at, latitude, longitude, offsets)
    height = heights[:, 0]
    filled, east_grade, north_grade = _local_slope(heights, slope_m)
    exposure = np.clip(north_grade / 0.3, -1, 1) * np.sin(np.deg2rad(latitude))
    hollow = filled.mean(axis=1) - height
    shelter = np.nan_to_num(hollow) if landform_m is None else _shelter(heights[:, 5:], height)
    return TerrainSite(
        height, np.hypot(east_grade, north_grade), np.nan_to_num(exposure),
        np.nan_to_num(hollow), shelter, np.nan_to_num(np.ptp(filled, axis=1)),
    )
