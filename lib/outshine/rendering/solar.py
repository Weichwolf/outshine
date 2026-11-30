"""Finite solar disk transport at the airless spherical horizon."""

from dataclasses import dataclass
from math import asin, cos, pi, sin, sqrt

import numpy as np

from outshine.weather.air_profile import EARTH_RADIUS_KM, direct_sun_transmission

PROFILE_SIZE = 33
DISK_NODES, DISK_WEIGHTS = np.polynomial.legendre.leggauss(16)


@dataclass(frozen=True)
class SolarDiskTransport:
    horizon: float
    profile: np.ndarray | None
    texture_coordinate: tuple[float, float, float]
    transmission: tuple[float, float, float]
    beam_direction: tuple[float, float, float]


def solar_disk_transport(direction, radius, eye_m, aerosol):
    """Integrate the illuminated beam and retain extinction by viewing elevation."""
    height = max(0.0, eye_m) * 0.001
    horizon = -sqrt(height * (2 * EARTH_RADIUS_KM + height)) / (
        EARTH_RADIUS_KM + height
    )
    elevation = asin(float(np.clip(direction[2], -1, 1)))
    cutoff = asin(horizon)
    lower = max(elevation - radius, cutoff)
    upper = min(elevation + radius, pi / 2)
    if lower >= upper:
        return SolarDiskTransport(horizon, None, (0, 0, 0), (0, 0, 0), tuple(direction))

    verticals = np.linspace(sin(lower), sin(upper), PROFILE_SIZE)
    # Sample the clear side of the tangent ray. The camera mask clips its other side.
    profile = np.array(
        [
            direct_sun_transmission(eye_m, max(vertical, horizon + 1e-12), aerosol)
            for vertical in verticals
        ],
        dtype="f4",
    )
    texture_coordinate = (
        float(verticals[0]),
        float((PROFILE_SIZE - 1) / (PROFILE_SIZE * (verticals[-1] - verticals[0]))),
        0.5 / PROFILE_SIZE,
    )

    # Integrate horizontal strips of the small disk. The sine substitution
    # smooths the circular segment's square-root endpoints.
    edge = np.clip((lower - elevation) / radius, -1, 1)
    start = asin(edge)
    semi_interval = (pi / 2 - start) * 0.5
    nodes = start + semi_interval * (1 + DISK_NODES)
    offsets = radius * np.sin(nodes)
    weights = (2 / pi) * semi_interval * DISK_WEIGHTS * np.cos(nodes) ** 2
    rays = np.sin(np.clip(elevation + offsets, -pi / 2, pi / 2))
    transmission = tuple(
        float(weights @ np.interp(rays, verticals, band)) for band in profile.T
    )
    beam_direction = tuple(direction)
    if edge > -1 + 1e-12:
        altitude = elevation + float(weights @ offsets / weights.sum())
        horizontal = cos(altitude) / cos(elevation)
        beam_direction = (
            direction[0] * horizontal,
            direction[1] * horizontal,
            sin(altitude),
        )
    return SolarDiskTransport(
        horizon, profile, texture_coordinate, transmission, beam_direction
    )
