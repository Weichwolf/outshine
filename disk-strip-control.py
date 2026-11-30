"""Compare centre-ray transport with the finite solar disk's spherical horizon."""

import csv
import sys
from math import acos, asin, cos, degrees, pi, radians, sin, sqrt

import numpy as np
from outshine.weather.air_profile import EARTH_RADIUS_KM, direct_sun_transmission

LUMA = (0.2126, 0.7152, 0.0722)
RADIUS = radians(0.2666)
HEIGHTS_M = (5.338, 402.16, 3941.232)
SAMPLES, WEIGHTS = np.polynomial.legendre.leggauss(16)


def disk_cloud_free(altitude_m, elevation, cutoff):
    lowest = max(-RADIUS, cutoff - elevation)
    if lowest >= RADIUS:
        return 0.0
    half_span = (RADIUS - lowest) / 2
    offsets = lowest + (SAMPLES + 1) * half_span
    area = 2 * np.sqrt(np.maximum(0, RADIUS**2 - offsets**2))
    transmission = [
        np.dot(LUMA, direct_sun_transmission(altitude_m, sin(elevation + h), 0))
        for h in offsets
    ]
    # The 0.53° solar diameter differs negligibly from its tangent-plane circle.
    return float(half_span * np.dot(WEIGHTS * area, transmission) / (pi * RADIUS**2))


def main():
    writer = csv.writer(sys.stdout)
    writer.writerow(
        (
            "eye_m",
            "elevation_deg",
            "above_geometric_horizon_deg",
            "visible_disk_fraction",
            "centre_transmission_y",
            "disk_transmission_y",
        )
    )
    for altitude in HEIGHTS_M:
        cutoff = -acos(EARTH_RADIUS_KM / (EARTH_RADIUS_KM + altitude / 1000))
        for relative in np.linspace(-0.4, 0.4, 81):
            elevation = cutoff + radians(relative)
            normalized = min(1.0, max(-1.0, (cutoff - elevation) / RADIUS))
            visible = (acos(normalized) - normalized * sqrt(1 - normalized**2)) / pi
            center = float(
                np.dot(LUMA, direct_sun_transmission(altitude, sin(elevation), 0))
            )
            writer.writerow(
                (
                    altitude,
                    degrees(asin(sin(elevation)))
                    if cos(elevation) > 0
                    else degrees(elevation),
                    relative,
                    visible,
                    center,
                    disk_cloud_free(altitude, elevation, cutoff),
                )
            )


if __name__ == "__main__":
    main()
