"""Seeded, wind-advected cloud fields for the reference sky."""

from dataclasses import dataclass
from functools import cache
from math import isfinite

import numpy as np
from scipy.ndimage import gaussian_filter

RECIPE_VERSION = 2
WIND_KM_S = np.array((0.007, 0.0035))
KM_PER_DEGREE = (74.55, 111.18)
SUN_MAP_SIZE = 1024
SUN_MAP_RADIUS_KM = 32.0


@dataclass(frozen=True)
class CloudProfile:
    kind: int
    layer: tuple[float, float, float, float]
    origin_km: tuple[float, float]
    seed: int

    @property
    def archive_key(self):
        return (RECIPE_VERSION, self.kind, self.seed, *self.layer, *self.origin_km)

    def sun_map_origin(self, eye, datum_m):
        origin = np.array(eye, dtype=float)
        # The corners of the tangent plane also need to start below the layer.
        origin[2] = min(origin[2], self.layer[0] * 1000 - datum_m - 250)
        return origin

    def veil_parameters(self, eye_m):
        """Observer height, inverse thickness and extinction for the low cloud deck."""
        bottom, top, _, extinction = self.layer
        inverse_thickness = 1 / (top - bottom)
        # Use the lower density of the overcast field for a horizontally uniform veil.
        return (
            (eye_m * 0.001 - bottom) * inverse_thickness,
            inverse_thickness,
            0.32 * extinction,
        )


def cloud_base_km(elevation_m, temperature_c, dew_point_c):
    if (
        not all(map(isfinite, (elevation_m, temperature_c, dew_point_c)))
        or dew_point_c > temperature_c
    ):
        raise ValueError(
            "finite surface weather with dew point at or below temperature required"
        )
    # Estimate the lifting condensation level at 125 m/K above the station.
    return max(0.0, (elevation_m + 125 * (temperature_c - dew_point_c)) / 1000)


def cloud_profile(
    weather, longitude, latitude, eye_xy, elapsed_s, seed, *, surface_weather=None
):
    settings = {
        "broken-cloud": (1, (1.45, 2.95, 0.58, 5.5)),
        "overcast": (2, (0.90, 1.36, 0.37, 18.0)),
    }.get(weather)
    if settings is None:
        return None
    kind, layer = settings
    if surface_weather is not None:
        bottom, top, threshold, extinction = layer
        base = cloud_base_km(**surface_weather)
        layer = (base, base + (top - bottom), threshold, extinction)
    site = np.asarray((longitude - 16, latitude - 48)) * KM_PER_DEGREE
    origin = site + np.asarray(eye_xy) * 0.001 - WIND_KM_S * elapsed_s
    return CloudProfile(kind, layer, tuple(origin), seed)


@cache
def cloud_noise(seed):
    """Create three repeatable, band-limited octave fields in a packed 3D texture."""
    rng = np.random.default_rng(seed)
    fields = []
    for deviation in (3.1, 2.0, 1.25):
        smooth = gaussian_filter(
            rng.standard_normal((64, 64, 64)), deviation, mode="wrap"
        )
        fields.append(np.clip(0.5 + 0.18 * smooth / smooth.std(), 0, 1))
    return np.stack(fields, axis=-1).astype("f4")
