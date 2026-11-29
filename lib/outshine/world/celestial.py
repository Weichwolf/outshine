"""Airless topocentric Sun and Moon for the Python renderers."""

from dataclasses import dataclass
from datetime import UTC, datetime
from math import asin, radians

import erfa
import numpy as np

AU_KM = 149_597_870.700
LIGHT_DAYS_PER_AU = AU_KM / (299_792.458 * 86_400)
SOLAR_RADIUS_KM = 695_700
LUNAR_RADIUS_KM = 1_737.4


@dataclass(frozen=True)
class ApparentDisk:
    direction: np.ndarray  # Unit vector in local east, north, up coordinates.
    distance_au: float
    angular_radius_rad: float


@dataclass(frozen=True)
class CelestialBodies:
    sun: ApparentDisk
    moon: ApparentDisk
    lunar_illuminated_fraction: float

    @property
    def solar_irradiance_scale(self) -> float:
        return self.sun.distance_au**-2


def _barycentric_position(tt1, tt2, *, lunar):
    earth_heliocentric, earth_barycentric = erfa.epv00(tt1, tt2)
    if lunar:
        return earth_barycentric["p"] + erfa.moon98(tt1, tt2)["p"]
    return earth_barycentric["p"] - earth_heliocentric["p"]


def _observed_body(tt1, tt2, astrom, *, lunar):
    # Iterate the light travel time with the observer fixed at reception.
    emission = tt2
    for _ in range(3):
        position = _barycentric_position(tt1, emission, lunar=lunar)
        line_of_sight = position - astrom["eb"]
        distance = float(np.linalg.norm(line_of_sight))
        emission = tt2 - distance * LIGHT_DAYS_PER_AU

    apparent = erfa.ab(
        line_of_sight / distance, astrom["v"], astrom["em"], astrom["bm1"]
    )
    ra, dec = erfa.c2s(astrom["bpn"] @ apparent)
    azimuth, zenith, *_ = erfa.atioq(ra, dec, astrom)
    enu = erfa.s2c(np.pi / 2 - azimuth, np.pi / 2 - zenith)
    radius = LUNAR_RADIUS_KM if lunar else SOLAR_RADIUS_KM
    return ApparentDisk(enu, distance, asin(radius / (distance * AU_KM))), position


def celestial_bodies(
    latitude: float, longitude: float, altitude_m: float, time: datetime
) -> CelestialBodies:
    """Use geodetic degrees, observer height in metres and an aware timestamp.

    ERFA uses the built-in Earth and Moon ephemerides at TT, approximates UT1
    by UTC and sets polar motion and atmospheric refraction to zero. Use modern
    dates within the Earth model's documented 1900–2100 validity window.
    """
    if time.utcoffset() is None:
        raise ValueError("celestial observations require a timezone-aware timestamp")
    time = time.astimezone(UTC)
    utc1, utc2 = erfa.dtf2d(
        "UTC",
        time.year,
        time.month,
        time.day,
        time.hour,
        time.minute,
        time.second + time.microsecond / 1e6,
    )
    tt1, tt2 = erfa.taitt(*erfa.utctai(utc1, utc2))
    astrom, _ = erfa.apco13(
        utc1,
        utc2,
        dut1=0.0,
        elong=radians(longitude),
        phi=radians(latitude),
        hm=altitude_m,
        xp=0.0,
        yp=0.0,
        phpa=0.0,
        tc=10.0,
        rh=0.0,
        wl=0.55,
    )
    sun, sun_position = _observed_body(tt1, tt2, astrom, lunar=False)
    moon, moon_position = _observed_body(tt1, tt2, astrom, lunar=True)
    moon_to_sun = sun_position - moon_position
    moon_to_observer = astrom["eb"] - moon_position
    phase_cosine = np.dot(moon_to_sun, moon_to_observer) / (
        np.linalg.norm(moon_to_sun) * moon.distance_au
    )
    phase = float((1.0 + np.clip(phase_cosine, -1.0, 1.0)) * 0.5)
    return CelestialBodies(sun, moon, phase)
