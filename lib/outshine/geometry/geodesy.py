"""WGS84 positions and local east, north and up axes."""

from dataclasses import dataclass
from typing import ClassVar

import numpy as np

ECCENTRICITY_SQUARED = 6.6943799901413165e-3


def ecef(latitude, longitude, height):
    latitude, longitude, height = np.broadcast_arrays(latitude, longitude, height)
    if (
        not all(np.isfinite(value).all() for value in (latitude, longitude, height))
        or np.any(abs(latitude) > 90)
        or np.any(abs(longitude) > 180)
    ):
        raise ValueError("finite WGS84 geographic coordinates required")
    # Keep the trigonometric intermediates local to each block on long
    # point streams. Small arrays and multidimensional grids use one pass.
    block = 16384
    if latitude.ndim != 1 or len(latitude) <= block:
        return np.stack(_ecef_components(latitude, longitude, height), axis=-1)
    for start in range(0, len(latitude), block):
        rows = slice(start, start + block)
        xyz = _ecef_components(latitude[rows], longitude[rows], height[rows])
        if start == 0:
            result = np.empty((len(latitude), 3), dtype=np.result_type(*xyz))
        np.stack(xyz, axis=-1, out=result[rows])
    return result


def _ecef_components(latitude, longitude, height):
    lat, lon = np.deg2rad(latitude), np.deg2rad(longitude)
    sine = np.sin(lat)
    prime = 6378137.0 / np.sqrt(1 - ECCENTRICITY_SQUARED * sine ** 2)
    radius = (prime + height) * np.cos(lat)
    return radius * np.cos(lon), radius * np.sin(lon), (prime * (1 - ECCENTRICITY_SQUARED) + height) * sine


def axes(latitude, longitude):
    lat, lon = np.deg2rad((latitude, longitude))
    return np.array(
        (
            (-np.sin(lon), np.cos(lon), 0),
            (-np.sin(lat) * np.cos(lon), -np.sin(lat) * np.sin(lon), np.cos(lat)),
            (np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)),
        )
    )


def orthographic_ecef(latitude, longitude, x, y):
    """Lift local orthographic east/north metres onto the near WGS84 surface."""
    east, north, up = axes(latitude, longitude)
    origin = ecef(latitude, longitude, 0)
    # In the ellipsoid metric, origin is orthogonal to both tangent axes.
    # Solve a*z² + 2*b*z + c = 0 along up without subtracting near-equal roots.
    stretch = ECCENTRICITY_SQUARED / (1 - ECCENTRICITY_SQUARED)
    a = 1 + stretch * up[2]**2
    b = origin @ up + stretch * up[2] * (origin[2] + north[2] * y)
    c = x * x + y * y * (1 + stretch * north[2]**2)
    z = -c / (b + np.sqrt(b * b - a * c))
    return np.stack([
        p + e * x + n * y + u * z
        for p, e, n, u in zip(origin, east, north, up, strict=True)
    ], axis=-1)


def local_metric(longitude, latitude, origin, metres):
    east = longitude - origin[0]
    east = np.where(np.abs(east) > 180, east - np.sign(east) * 360, east)
    return np.column_stack((east, latitude - origin[1])) * metres


def local_geography(xy, origin, metres):
    """Invert local_metric for an N by 2 window within half a world of origin."""
    lonlat = xy / metres + origin
    longitude = lonlat[:, 0]
    across = np.abs(longitude) > 180
    longitude[across] -= np.sign(longitude[across]) * 360
    return lonlat


def metres_at(latitude):
    latitude = np.deg2rad(latitude)
    return np.array(
        [
            111412.84 * np.cos(latitude) - 93.5 * np.cos(3 * latitude),
            111132.92 - 559.82 * np.cos(2 * latitude),
        ]
    )


@dataclass(frozen=True, slots=True)
class LocalMetricFrame:
    lat: float
    lon: float
    datum: float
    metres: tuple[float, float]
    horizontal_crs: ClassVar[str] = "EPSG:4326"

    def metric(self, longitude, latitude):
        return local_metric(longitude, latitude, (self.lon, self.lat), self.metres)
