"""WGS84 positions and local east, north and up axes."""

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
