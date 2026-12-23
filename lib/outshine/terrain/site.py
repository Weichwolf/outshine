"""Metric terrain observations at a geographic site, independent of the view."""

from typing import NamedTuple

import numpy as np

from outshine.geometry.geodesy import local_metric, metres_at
from outshine.sources.elevation import (
    Elevation,
    dem_longitude,
    terrarium_kernel,
)
from outshine.sources.tiles import MERCATOR_LATITUDE_LIMIT, _mercator_y

DIRECTIONS = np.array(((-1, 0), (1, 0), (0, -1), (0, 1)))


class TerrainSite(NamedTuple):
    height: np.ndarray
    grade: np.ndarray
    solar_exposure: np.ndarray
    hollow_m: np.ndarray
    shelter_m: np.ndarray
    relief_m: np.ndarray


class DEMHeights(NamedTuple):
    elevation: Elevation
    frame: object = None

    def __call__(self, lat, lon):
        if self.frame is not None and not self._near_origin(lat, lon):
            origin = self.frame.lon, self.frame.lat
            points = local_metric(lon.ravel(), lat.ravel(), origin, self.frame.metres)
            x, y = (points / self.frame.metres + origin).T
            lat, lon = y.reshape(lat.shape), dem_longitude(x).reshape(lon.shape)
        values, _ = self.elevation.sample_with_zoom(lat, lon, allow_missing=True)
        return values if self.frame is None else values - self.frame.datum

    def can_share_probes(self, lat, lon, reach_m):
        """Can all local probes use the same coordinates as absolute DEM samples?"""
        # Even at the Mercator limit a degree on either axis exceeds 9 km.
        margin = reach_m / 9000
        return (
            lat.size > 0 and np.abs(lat).max() + margin < MERCATOR_LATITUDE_LIMIT
            and np.abs(lon).max() + margin < 180 and self._near_origin(lat, lon, margin)
        )

    def _near_origin(self, lat, lon, margin=0.0):
        # Near the origin, subtraction is exact and the two scale roundings
        # cost less than half an ulp. Else retain the local frame round trip.
        return not lat.size or all(
            axis.dtype == np.float64 and abs(value) >= np.finfo(float).tiny
            and value - abs(value) / 16 < axis.min() - margin
            and axis.max() + margin < value + abs(value) / 16
            for value, axis in ((self.frame.lon, lon), (self.frame.lat, lat))
        )

    def packed(self, latitude, longitude, east, north, offsets, rows):
        # Pair west with south and east with north for each probe distance.
        # Keep projection in NumPy to preserve the reference transcendental functions.
        width = (len(offsets) + 1) // 2
        # Fill one contiguous direction at a time.
        lat = np.empty((len(latitude), width), order="F")
        lon = np.empty((len(longitude), width), order="F")
        lat[:, 0], lon[:, 0] = latitude, longitude
        for i, distance in enumerate(offsets[2::4, 0]):
            dx, dy = distance / east, distance / north
            lat[:, 2 * i + 1], lat[:, 2 * i + 2] = latitude - dy, latitude + dy
            lon[:, 2 * i + 1], lon[:, 2 * i + 2] = longitude - dx, longitude + dx
        lon += 180
        if not (lon.min() > 0 and lon.max() < 360 and np.abs(lat).max() < MERCATOR_LATITUDE_LIMIT):
            return None
        lon -= 180
        if lon.min() <= -180 or (self.frame is not None and not self._near_origin(lat, lon)):
            return None
        world = np.empty((*lon.shape, 2))
        lon += 180
        lon /= 360
        world[:, :, 0] = lon
        y = _mercator_y(lat, out=lat)
        world[:, :, 1] = y if rows is None else y[rows]
        values = self.elevation.cardinal_heights(world)
        if values is not None and self.frame is not None:
            values -= self.frame.datum
        return values


def _mirrored_rows(latitude):
    """Share the latitude axis of a symmetric projected grid."""
    # A mirrored row has equal neighbours at its midpoint. Verify the
    # entire grid before projecting just its first half.
    middle = np.flatnonzero(latitude[1:] == latitude[:-1])
    if not len(middle):
        return latitude, None
    half = middle[0] + 1
    if len(latitude) % (2 * half):
        return latitude, None
    grid = latitude.reshape(-1, 2 * half)
    west = grid[:, :half]
    if not np.array_equal(west, grid[:, half:][:, ::-1]):
        return latitude, None
    indices = np.arange(west.size).reshape(west.shape)
    return west.ravel(), np.concatenate((indices, indices[:, ::-1]), axis=1).ravel()


def _probe_heights(height_at, latitude, longitude, offsets):
    large = len(latitude) >= 1024 and latitude.dtype == longitude.dtype == np.float64
    # In regular fields the metric scale and all north/south offsets are
    # constant along a parallel. Group only exactly equal latitudes.
    rows = None
    if large and np.count_nonzero(np.diff(latitude[:128])) < 32:
        starts = np.r_[0, np.flatnonzero(latitude[1:] != latitude[:-1]) + 1]
        if len(starts) * 2 < len(latitude):
            rows = np.repeat(np.arange(len(starts)), np.diff(np.r_[starts, len(latitude)]))
            latitude = latitude[starts]
    elif large and np.count_nonzero(np.diff(longitude[:128])) < 32:
        # Woodland vertices arrive in longitude order. Project a parallel
        # once across columns, then restore the original receiver order.
        parallels, inverse = np.unique(latitude, return_inverse=True)
        if len(parallels) * 2 < len(latitude):
            latitude, rows = parallels, inverse
    elif large:
        latitude, rows = _mirrored_rows(latitude)
    east, north = metres_at(latitude)

    def wrap(values):
        shifted = values + 180
        if not (large and shifted.min() >= 0 and shifted.max() < 360):
            shifted %= 360
        return np.maximum(shifted - 180, np.nextafter(-180.0, 0.0))

    if large:
        # Cardinal neighbours move along one axis. Wrap the unchanged
        # longitude just once for the centre and both north/south pairs.
        if rows is not None:
            east = east[rows]
        if (
            isinstance(height_at, DEMHeights) and type(height_at.elevation) is Elevation
            and terrarium_kernel.get() is not None and len(offsets) in (5, 9, 13)
            and 32768 <= len(longitude) * len(offsets) <= 1 << 23
        ):
            packed = height_at.packed(latitude, longitude, east, north, offsets, rows)
            if packed is not None:
                return packed
        lat = np.empty((len(latitude), len(offsets)))
        lon = np.empty((len(longitude), len(offsets)))
        centre = wrap(longitude)
        for col, (dx, dy) in enumerate(offsets):
            lat[:, col] = latitude + dy / north if dy else latitude
            lon[:, col] = wrap(longitude + dx / east) if dx else centre
    else:
        lat = latitude[:, None] + offsets[:, 1] / north[:, None]
        lon = wrap(longitude[:, None] + offsets[:, 0] / east[:, None])
    limit = np.nextafter(MERCATOR_LATITUDE_LIMIT, 0.0)
    covered = np.abs(lat) <= limit
    if rows is not None:
        lat = lat[rows]
    if large and covered.all():
        return height_at(lat, lon)
    if rows is not None:
        covered = covered[rows]
    return np.where(covered, height_at(np.clip(lat, -limit, limit), lon), np.nan)


def _local_slope(height, local, slope_m):
    if local.dtype == np.float64 and slope_m > 0 and np.isfinite(local).all():
        west, east, south, north = local.T
        return local, (east - west) / (2 * slope_m), (north - south) / (2 * slope_m)
    available = np.isfinite(local)
    filled = np.where(available, local, height[:, None])
    # At a sampling boundary, retain the one-sided derivative if available.
    span = slope_m * (available[:, 1::2].astype(int) + available[:, ::2])
    rise = filled[:, 1::2] - filled[:, ::2]
    east_grade, north_grade = np.divide(rise, span, out=np.zeros_like(rise), where=span > 0).T
    return filled, east_grade, north_grade


def _clean_probe(values):
    # Interior probes normally need no replacements. Avoid allocating
    # separate NaN and signed infinity masks until a boundary is hit.
    return values if np.isfinite(values).all() else np.nan_to_num(values, copy=False)


def _hollow(neighbours, height):
    # Match NumPy's four-term sum in left-to-right order across the batch.
    if neighbours.dtype == np.float64:
        west, east, south, north = neighbours.T
        mean = (west + east + south + north) * 0.25
    else:
        mean = neighbours.mean(axis=1)
    return _clean_probe(mean - height)


def sample_grade(height_at, latitude, longitude, slope_m):
    """Read only the centre and four neighbours for a slope decision."""
    offsets = np.vstack((np.zeros((1, 2)), slope_m * DIRECTIONS))
    heights = _probe_heights(height_at, latitude, longitude, offsets)
    return _grade(heights[:, 0], heights[:, 1:5], slope_m)


def _grade(height, neighbours, slope_m):
    filled, east, north = _local_slope(height, neighbours, slope_m)
    return height, np.hypot(east, north), _hollow(filled, height)


def _shelter(broad, height):
    available = np.isfinite(broad)
    if not available.all():
        broad = np.where(available, broad, height[:, None])
    return _hollow(broad, height)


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
    return _site(heights, latitude, slope_m, landform_m)


def site_and_grade(height_at, latitude, longitude, slope_m, landform_m, grade_m, *, site_datum=None):
    """Share the centre and metric frame across three cardinal probe radii."""
    offsets = np.vstack((np.zeros((1, 2)), slope_m * DIRECTIONS, landform_m * DIRECTIONS, grade_m * DIRECTIONS))
    heights = _probe_heights(height_at, latitude, longitude, offsets)
    local = heights[:, :9]
    if site_datum is not None:
        # Round the local elevations before differencing, keeping the mineral
        # grade and its centre in the absolute elevation frame.
        local = local - site_datum
    site = _site(local, latitude, slope_m, landform_m)
    return site, _grade(site.height if site_datum is None else heights[:, 0], heights[:, 9:13], grade_m)


def _site(heights, latitude, slope_m, landform_m):
    height = heights[:, 0]
    filled, east_grade, north_grade = _local_slope(height, heights[:, 1:5], slope_m)
    exposure = np.clip(north_grade / 0.3, -1, 1) * np.sin(np.deg2rad(latitude))
    hollow = _hollow(filled, height)
    shelter = hollow.copy() if landform_m is None else _shelter(heights[:, 5:], height)
    west, east, south, north = filled.T
    high = np.maximum(np.maximum(west, east), np.maximum(south, north))
    low = np.minimum(np.minimum(west, east), np.minimum(south, north))
    return TerrainSite(
        height, np.hypot(east_grade, north_grade), _clean_probe(exposure),
        hollow, shelter, _clean_probe(high - low),
    )
