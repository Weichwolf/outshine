"""Geodetic spotlight inputs and the shared reference irradiance scale."""

from dataclasses import dataclass
from math import cos, isfinite, radians, sin

from outshine.rendering.sky_environment import REFERENCE_SOLAR_IRRADIANCE, V_LUMA

# Approximate normal solar illuminance at 1 AU above the atmosphere.
REFERENCE_SOLAR_LUX = 127_500.0


@dataclass(frozen=True, slots=True)
class Spotlight:
    latitude: float
    longitude: float
    elevation_m: float
    heading_deg: float
    pitch_deg: float
    beam_deg: float
    intensity_cd: float
    reach_m: float
    linear_rgb: tuple[float, float, float] = (1.0, 1.0, 1.0)
    blend: float = 0.3
    radius_m: float = 0.05

    @classmethod
    def from_local(cls, frame, position, **parameters):
        east, north, height = position
        longitude = frame.lon + east / frame.metres[0]
        latitude = frame.lat + north / frame.metres[1]
        return cls(
            latitude, (longitude + 180) % 360 - 180, frame.datum + height, **parameters
        )

    def __post_init__(self):
        values = (
            self.latitude,
            self.longitude,
            self.elevation_m,
            self.heading_deg,
            self.pitch_deg,
            self.beam_deg,
            self.intensity_cd,
            self.reach_m,
            self.blend,
            self.radius_m,
        )
        if (
            not all(map(isfinite, values))
            or abs(self.latitude) >= 85.05112878
            or abs(self.longitude) > 180
            or abs(self.pitch_deg) > 90
            or not 1 <= self.beam_deg < 180
            or not 0 < self.radius_m < self.reach_m
            or not 0 <= self.blend <= 1
            or self.intensity_cd < 0
        ):
            raise ValueError("invalid geodetic spotlight or photometric dimensions")
        if (
            len(self.linear_rgb) != 3
            or any(not isfinite(value) or value < 0 for value in self.linear_rgb)
            or max(self.linear_rgb) == 0
        ):
            raise ValueError(
                "spotlight colour needs three nonnegative linear RGB values"
            )

    @property
    def direction(self):
        heading, pitch = radians(self.heading_deg), radians(self.pitch_deg)
        return (sin(heading) * cos(pitch), cos(heading) * cos(pitch), sin(pitch))

    @property
    def beam_cosines(self):
        edge = cos(radians(self.beam_deg / 2))
        return edge, edge + (1 - edge) * self.blend

    @property
    def reference_intensity(self):
        luma = float(V_LUMA @ self.linear_rgb)
        gain = self.intensity_cd * (REFERENCE_SOLAR_IRRADIANCE / REFERENCE_SOLAR_LUX)
        return tuple(channel / luma * gain for channel in self.linear_rgb)

    def position(self, source):
        east, north = source.metric(self.longitude, self.latitude)[0]
        return east, north, self.elevation_m - source.datum
