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
class LunarGeometry:
    emission_tdb: tuple[float, float]
    toward_observer: np.ndarray  # Moon-centred vectors in inertial axes.
    toward_sun: np.ndarray
    enu_to_icrf: np.ndarray


@dataclass(frozen=True)
class CelestialBodies:
    sun: ApparentDisk
    moon: ApparentDisk
    lunar_illuminated_fraction: float
    lunar_geometry: LunarGeometry
    astrom: np.void

    @property
    def solar_irradiance_scale(self) -> float:
        return self.sun.distance_au**-2


def _barycentric_state(tt1, tt2, *, lunar):
    earth_heliocentric, earth_barycentric = erfa.epv00(tt1, tt2)
    if lunar:
        moon = erfa.moon98(tt1, tt2)
        return earth_barycentric["p"] + moon["p"], earth_barycentric["v"] + moon["v"]
    return earth_barycentric["p"] - earth_heliocentric["p"], None


def _observed_body(tt1, tt2, astrom, *, lunar):
    # Iterate the light travel time with the observer fixed at reception.
    emission = tt2
    for _ in range(3):
        position, velocity = _barycentric_state(tt1, emission, lunar=lunar)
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
    return (
        ApparentDisk(enu, distance, asin(radius / (distance * AU_KM))),
        position,
        velocity,
    )


def _enu_to_icrf(latitude, astrom):
    rotation = astrom["eral"]
    sin_h, cos_h = np.sin(rotation), np.cos(rotation)
    sin_l, cos_l = np.sin(latitude), np.cos(latitude)
    enu_to_cirs = np.array(
        [
            [-sin_h, -sin_l * cos_h, cos_l * cos_h],
            [cos_h, -sin_l * sin_h, cos_l * sin_h],
            [0.0, cos_l, sin_l],
        ]
    )
    return astrom["bpn"].T @ enu_to_cirs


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
    latitude_rad = radians(latitude)
    astrom, _ = erfa.apco13(
        utc1,
        utc2,
        dut1=0.0,
        elong=radians(longitude),
        phi=latitude_rad,
        hm=altitude_m,
        xp=0.0,
        yp=0.0,
        phpa=0.0,
        tc=10.0,
        rh=0.0,
        wl=0.55,
    )
    sun, sun_position, _ = _observed_body(tt1, tt2, astrom, lunar=False)
    moon, moon_position, velocity = _observed_body(tt1, tt2, astrom, lunar=True)
    moon_to_sun = sun_position - moon_position
    moon_to_observer = astrom["eb"] - moon_position
    solar_range = np.linalg.norm(moon_to_sun)
    phase_cosine = np.dot(moon_to_sun, moon_to_observer) / (
        solar_range * moon.distance_au
    )
    phase = float((1.0 + np.clip(phase_cosine, -1.0, 1.0)) * 0.5)
    emission = tt2 - moon.distance_au * LIGHT_DAYS_PER_AU
    tdb_offset = erfa.dtdb(tt1, emission, 0.0, 0.0, 0.0, 0.0)
    velocity *= LIGHT_DAYS_PER_AU
    geometry = LunarGeometry(
        erfa.tttdb(tt1, emission, tdb_offset),
        moon_to_observer / moon.distance_au,
        erfa.ab(
            moon_to_sun / solar_range,
            velocity,
            solar_range,
            np.sqrt(1 - velocity @ velocity),
        ),
        _enu_to_icrf(latitude_rad, astrom),
    )
    return CelestialBodies(sun, moon, phase, geometry, astrom)
