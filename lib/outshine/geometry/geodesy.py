"""WGS84 positions and local east, north and up axes."""

from dataclasses import dataclass
from typing import ClassVar

import numpy as np


def ecef(latitude, longitude, height):
    latitude, longitude, height = np.broadcast_arrays(latitude, longitude, height)
    if (
        not all(np.isfinite(value).all() for value in (latitude, longitude, height))
        or np.any(abs(latitude) > 90)
        or np.any(abs(longitude) > 180)
    ):
        raise ValueError("finite WGS84 geographic coordinates required")
    lat, lon = np.deg2rad(latitude), np.deg2rad(longitude)
    eccentricity2 = 6.6943799901413165e-3
    prime = 6378137.0 / np.sqrt(1 - eccentricity2 * np.sin(lat) ** 2)
    return np.stack(
        (
            (prime + height) * np.cos(lat) * np.cos(lon),
            (prime + height) * np.cos(lat) * np.sin(lon),
            (prime * (1 - eccentricity2) + height) * np.sin(lat),
        ),
        axis=-1,
    )


def axes(latitude, longitude):
    lat, lon = np.deg2rad((latitude, longitude))
    return np.array(
        (
            (-np.sin(lon), np.cos(lon), 0),
            (-np.sin(lat) * np.cos(lon), -np.sin(lat) * np.sin(lon), np.cos(lat)),
            (np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)),
        )
    )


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
