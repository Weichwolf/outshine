"""Centred IGRF dipole geometry and an activity-dependent auroral oval."""

from dataclasses import dataclass
from datetime import UTC, datetime
from math import isfinite

import numpy as np

# IGRF-14 degree-one g10, g11 and h11 in nT. The 2030 endpoint uses the
# published 2025–2030 secular variation of 12.6, 10.0 and -21.5 nT/year.
_IGRF14 = np.array(
    [
        (1900, -31543, -2298, 5922),
        (1905, -31464, -2298, 5909),
        (1910, -31354, -2297, 5898),
        (1915, -31212, -2306, 5875),
        (1920, -31060, -2317, 5845),
        (1925, -30926, -2318, 5817),
        (1930, -30805, -2316, 5808),
        (1935, -30715, -2306, 5812),
        (1940, -30654, -2292, 5821),
        (1945, -30594, -2285, 5810),
        (1950, -30554, -2250, 5815),
        (1955, -30500, -2215, 5820),
        (1960, -30421, -2169, 5791),
        (1965, -30334, -2119, 5776),
        (1970, -30220, -2068, 5737),
        (1975, -30100, -2013, 5675),
        (1980, -29992, -1956, 5604),
        (1985, -29873, -1905, 5500),
        (1990, -29775, -1848, 5406),
        (1995, -29692, -1784, 5306),
        (2000, -29619.4, -1728.2, 5186.1),
        (2005, -29554.63, -1669.05, 5077.99),
        (2010, -29496.57, -1586.42, 4944.26),
        (2015, -29441.46, -1501.77, 4795.99),
        (2020, -29403.41, -1451.37, 4653.35),
        (2025, -29350.0, -1410.3, 4545.5),
        (2030, -29287.0, -1360.3, 4438.0),
    ]
)


@dataclass(frozen=True)
class GeomagneticActivity:
    """Planetary Kp and optional hourly Dst and AE in nanotesla."""

    kp: float
    dst_nt: float = 0.0
    ae_nt: float = 0.0

    def __post_init__(self):
        if (
            not all(map(isfinite, (self.kp, self.dst_nt, self.ae_nt)))
            or not 0 <= self.kp <= 9
            or self.ae_nt < 0
        ):
            raise ValueError(
                "geomagnetic activity requires finite Kp in [0, 9], Dst and nonnegative AE"
            )


def dipole_north(time):
    """Unit vector along the north magnetic axis in Earth-fixed coordinates."""
    if time.utcoffset() is None:
        raise ValueError("geomagnetic time requires an explicit timezone")
    time = time.astimezone(UTC)
    year = datetime(time.year, 1, 1, tzinfo=UTC)
    following = datetime(time.year + 1, 1, 1, tzinfo=UTC)
    epoch = time.year + (time - year) / (following - year)
    g10, g11, h11 = [
        np.interp(epoch, _IGRF14[:, 0], values) for values in _IGRF14[:, 1:].T
    ]
    axis = np.array([-g11, -h11, -g10])
    return axis / np.linalg.norm(axis)


def oval_boundaries(activity, daylight_sector):
    """Return the red equatorward boundary and green emission centre in degrees."""
    green = 68.0 - 1.50 * activity.kp + 6.0 * daylight_sector
    red = green - 2.0
    # Yokoyama et al.'s storm minimum relationship, used as a bound on expansion.
    if activity.dst_nt < -75:
        cosine = np.clip((12 - activity.dst_nt) / 2200, 0, 1) ** (1 / 6)
        storm_boundary = np.rad2deg(np.arccos(cosine)) + 7.0 * daylight_sector
        storm_weight = min(1, (-activity.dst_nt - 75) / 75)
        red += storm_weight * np.minimum(storm_boundary - red, 0)
    return red, green
