"""Atmospheric density and extinction for matched clear and hazy views."""

from functools import lru_cache

import numpy as np

EARTH_RADIUS_KM = 6360.0
ATMOSPHERE_TOP_KM = 100.0
RAYLEIGH_HEIGHT_KM = 8.0
RAYLEIGH_SCATTERING_PER_KM = (0.005802, 0.013558, 0.033100)
AEROSOL_HEIGHT_KM = 1.2
AEROSOL_COLUMN_HEIGHT_KM = 12 * AEROSOL_HEIGHT_KM
OZONE_CENTRE_KM = 25.0
OZONE_HALF_WIDTH_KM = 15.0
OZONE_ABSORPTION_PER_KM = (0.000650, 0.001881, 0.000085)
nodes, weights = np.polynomial.legendre.leggauss(6)
COLUMN_SAMPLES = tuple(zip(0.5 * (1 + nodes), 0.5 * weights, strict=True))
COLUMN_NODES, COLUMN_WEIGHTS = np.polynomial.legendre.leggauss(12)


def aerosol_extinction(weather, optical_depth_550=None, elevation_m=0.0):
    """Resolve sea-level extinction from the 550 nm column above the instrument."""
    try:
        preset = {"clear": 0.0, "haze": 0.04, "broken-cloud": 0.0, "overcast": 0.0}[
            weather
        ]
    except KeyError as error:
        raise ValueError(f"unsupported reference weather {weather!r}") from error
    if optical_depth_550 is None:
        return preset
    height = max(0.0, elevation_m * 0.001)
    return float(
        optical_depth_550 * np.exp(height / AEROSOL_HEIGHT_KM) / AEROSOL_HEIGHT_KM
    )


def direct_sun_transmission(eye_m, sun_vertical, aerosol):
    """Integrate the reference atmosphere along the ray toward the sun."""
    return tuple(column_transmission(eye_m, np.array([sun_vertical]), aerosol)[0])


def column_transmission(eye_m, directions, aerosol):
    """Integrate one row per ray, sharing the radial shell geometry."""
    height = max(0.0, eye_m * 0.001)
    radius = EARTH_RADIUS_KM + height
    vertical = radius * np.asarray(directions, dtype=float)
    squared = np.float_power(vertical, 2)
    blocked = (vertical < 0) & (squared >= height * (radius + EARTH_RADIUS_KM))
    # Reverse blocked rays before sampling to avoid integrating through the planet.
    vertical = np.where(blocked, -vertical, vertical)
    # Split the integral at ozone's changes of slope and at the lowest point of
    # a dipping ray. Each segment then has smooth densities.
    levels = np.array(
        [
            OZONE_CENTRE_KM - OZONE_HALF_WIDTH_KM,
            OZONE_CENTRE_KM,
            OZONE_CENTRE_KM + OZONE_HALF_WIDTH_KM,
            ATMOSPHERE_TOP_KM,
        ]
    )
    radial = (levels - height) * (2 * EARTH_RADIUS_KM + levels + height)
    root = np.sqrt(np.maximum(squared[:, None] + radial, 0))
    turn = -vertical[:, None]
    start = np.maximum(0.0, turn - root[:, -1:])
    # Rays missing the atmosphere have an empty integration interval.
    reach = np.maximum(start, turn + root[:, -1:])
    boundaries = np.concatenate((start, turn - root, turn + root, turn), axis=1)
    edges = np.sort(np.clip(boundaries, start, reach), axis=1)
    left, right = edges[:, :-1], edges[:, 1:]
    half = 0.5 * (right - left)
    distance = left[..., None] + half[..., None] * (1 + COLUMN_NODES)
    delta = distance * (2 * vertical[:, None, None] + distance)
    altitude = height + delta / (np.sqrt(radius**2 + delta) + radius)
    rayleigh = np.exp(-altitude / RAYLEIGH_HEIGHT_KM)
    mie = np.exp(-altitude / AEROSOL_HEIGHT_KM)
    ozone = np.maximum(0.0, 1 - abs(altitude - OZONE_CENTRE_KM) / OZONE_HALF_WIDTH_KM)

    def column(density):
        return (half[:, None, :] @ (density @ COLUMN_WEIGHTS)[..., None])[:, 0, :]

    depth = (
        column(rayleigh) * np.array(RAYLEIGH_SCATTERING_PER_KM)
        + column(mie) * aerosol
        + column(ozone) * np.array(OZONE_ABSORPTION_PER_KM)
    )
    transmission = np.exp(-depth)
    transmission[blocked] = 0
    return transmission


@lru_cache(maxsize=4)
def _air_table(height_m, aerosol):
    """Retain the optical column across camera turns at the same elevation."""
    radius = EARTH_RADIUS_KM + max(height_m, 0) / 1000
    horizon = -np.rad2deg(np.arccos(EARTH_RADIUS_KM / radius))
    altitudes = np.r_[
        np.linspace(horizon, 6, 37), np.arange(8, 26, 2), np.arange(26, 90, 4), 90
    ]
    directions = np.sin(np.deg2rad(altitudes))
    return directions, column_transmission(height_m, directions, aerosol)


def directional_air_transmission(height_m, vertical, aerosol):
    """Sample the shared optical column for multiple sky directions."""
    directions, samples = _air_table(float(height_m), float(aerosol))
    return np.stack(
        [np.interp(vertical, directions, band, left=0.0) for band in samples.T], axis=1
    )
