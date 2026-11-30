"""Seeded, wind-advected cloud fields for the reference sky."""

from dataclasses import dataclass
from functools import cache
from math import isfinite
from typing import NamedTuple

import numpy as np
from scipy.ndimage import gaussian_filter

from .visibility import VeilLayer

RECIPE_VERSION = 2
TIMED_RECIPE_VERSION = 4
WIND_KM_S = np.array((0.007, 0.0035))
KM_PER_DEGREE = (74.55, 111.18)
# Common repeat period of the 48, 12 and 4.7 km shader octaves.
NOISE_PERIOD_KM = 48 * 47
SUN_MAP_SIZE = 1024
SUN_MAP_RADIUS_KM = 32.0


class CloudBand(NamedTuple):
    bottom_km: float
    top_km: float
    threshold: float
    extinction_per_km: float
    overcast_mix: float


@dataclass(frozen=True)
class CloudProfile:
    kind: int
    bands: tuple[CloudBand, ...]
    origin_km: tuple[float, float]
    seed: int

    @property
    def layer(self):
        return self.bands[0][:4]

    @property
    def archive_key(self):
        if self.kind != 3:
            return (RECIPE_VERSION, self.kind, self.seed, *self.layer, *self.origin_km)
        return (
            TIMED_RECIPE_VERSION,
            self.kind,
            self.seed,
            *(value for band in self.bands for value in band),
            *self.origin_km,
        )

    def sun_map_origin(self, eye, datum_m):
        origin = np.array(eye, dtype=float)
        # The corners of the tangent plane also need to start below the layer.
        origin[2] = min(origin[2], self.bands[0].bottom_km * 1000 - datum_m - 250)
        return origin

    def shadow_bounds(self, datum_m):
        return tuple(
            (band.bottom_km * 1000 - datum_m, band.top_km * 1000 - datum_m)
            for band in self.bands
        )

    def veil_parameters(self, eye_m):
        return self.veil_layer().parameters(eye_m)

    def veil_layer(self):
        low = self.bands[0]
        weight = low.overcast_mix if self.kind == 3 else 1.0
        # Use the lower density of the overcast field for a horizontally uniform veil.
        return VeilLayer(
            low.bottom_km, low.top_km, 0.32 * weight * low.extinction_per_km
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
    return CloudProfile(
        kind, (CloudBand(*layer, float(kind == 2)),), tuple(origin), seed
    )


def observed_cloud_profile(state, longitude, latitude, eye_xy, seed):
    """Infer three cloud height bands and advect their fields with integrated ENU wind."""
    total = state.cloud_cover
    low, mid, high = (
        min(total, value)
        for value in (
            state.cloud_cover_low,
            state.cloud_cover_mid,
            state.cloud_cover_high,
        )
    )
    estimated_cover = 1 - (1 - low) * (1 - mid) * (1 - high)
    # Place only the absolute unresolved fraction in the low band. Near-total
    # upper cover should not amplify a rounding difference into low overcast.
    low = min(total, low + max(0.0, total - estimated_cover))
    ground = max(0, state.elevation_m * 0.001)
    low_base = min(cloud_base_km(**state.surface_weather), ground + 2.2)
    low_mix = min(1.0, max(0.0, (low - 0.65) / 0.35))
    low_top = min(low_base + 1.50 - 1.04 * low_mix, ground + 2.9)
    bands = (
        CloudBand(
            low_base,
            low_top,
            0.20 + 0.61 * (1 - low),
            low * (5.5 + 12.5 * low_mix),
            low_mix,
        ),
        CloudBand(
            ground + 3.0,
            ground + 4.2,
            0.20 + 0.61 * (1 - mid),
            5.0 * mid,
            min(1.0, max(0.0, (mid - 0.65) / 0.35)),
        ),
        CloudBand(
            ground + 6.0,
            ground + 6.7,
            0.20 + 0.61 * (1 - high),
            2.2 * high,
            min(1.0, max(0.0, (high - 0.65) / 0.35)),
        ),
    )
    # Fit a whole number of noise periods around longitude before reducing
    # the long-running displacement to the texture repeat interval.
    site = np.array(
        (longitude * (12 * NOISE_PERIOD_KM / 360), latitude * KM_PER_DEGREE[1])
    )
    drift = np.array((state.drift_east_km, state.drift_north_km))
    origin = np.remainder(site + np.asarray(eye_xy) * 0.001 - drift, NOISE_PERIOD_KM)
    return CloudProfile(3, bands, tuple(origin), seed)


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
