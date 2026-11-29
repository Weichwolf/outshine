"""Seeded, wind-advected cloud fields for the reference sky."""

from dataclasses import dataclass
from functools import cache
from math import isfinite

import numpy as np
from scipy.ndimage import gaussian_filter

from .visibility import VeilLayer

RECIPE_VERSION = 2
TIMED_RECIPE_VERSION = 3
WIND_KM_S = np.array((0.007, 0.0035))
KM_PER_DEGREE = (74.55, 111.18)
# Common repeat period of the 48, 12 and 4.7 km shader octaves.
NOISE_PERIOD_KM = 48 * 47
SUN_MAP_SIZE = 1024
SUN_MAP_RADIUS_KM = 32.0


@dataclass(frozen=True)
class CloudProfile:
    kind: int
    layer: tuple[float, float, float, float]
    origin_km: tuple[float, float]
    seed: int
    overcast_mix: float | None = None
    low_veil_weight: float = 1.0

    @property
    def archive_key(self):
        version = RECIPE_VERSION if self.overcast_mix is None else TIMED_RECIPE_VERSION
        key = (version, self.kind, self.seed, *self.layer, *self.origin_km)
        return key if self.overcast_mix is None else (*key, self.overcast_mix)

    def sun_map_origin(self, eye, datum_m):
        origin = np.array(eye, dtype=float)
        # The corners of the tangent plane also need to start below the layer.
        origin[2] = min(origin[2], self.layer[0] * 1000 - datum_m - 250)
        return origin

    def veil_parameters(self, eye_m):
        return self.veil_layer().parameters(eye_m)

    def veil_layer(self):
        bottom, top, _, extinction = self.layer
        # Use the lower density of the overcast field for a horizontally uniform veil.
        return VeilLayer(bottom, top, 0.32 * self.low_veil_weight * extinction)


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


def observed_cloud_profile(state, longitude, latitude, eye_xy, seed):
    """Infer a dominant cloud layer and advect it with integrated ENU wind."""
    cover = state.cloud_cover
    low, mid, high = (
        state.cloud_cover_low,
        state.cloud_cover_mid,
        state.cloud_cover_high,
    )
    mid *= 1 - low
    high *= 1 - low - mid
    low += max(0, cover - low - mid - high)
    total = low + mid + high
    weights = np.array((low, mid, high)) / total if total > 0 else np.array((1, 0, 0))
    base = cloud_base_km(**state.surface_weather)
    ground = max(0, state.elevation_m * 0.001)
    layer_base = float(weights @ (base, max(base, ground + 2), max(base, ground + 6)))
    mix = float(np.clip((cover - 0.65) / 0.35, 0, 1))
    near_thickness = 1.50 - 1.04 * mix
    thickness = float(weights @ (near_thickness, 1.2, 0.7))
    threshold = 0.20 + 0.61 * (1 - cover)
    extinction = cover * (5.5 + 12.5 * mix) * float(weights @ (1.0, 0.85, 0.35))
    # Fit a whole number of noise periods around longitude before reducing
    # the long-running displacement to the texture repeat interval.
    site = np.array(
        (longitude * (12 * NOISE_PERIOD_KM / 360), latitude * KM_PER_DEGREE[1])
    )
    drift = np.array((state.drift_east_km, state.drift_north_km))
    origin = np.remainder(site + np.asarray(eye_xy) * 0.001 - drift, NOISE_PERIOD_KM)
    return CloudProfile(
        3,
        (layer_base, layer_base + thickness, threshold, extinction),
        tuple(origin),
        seed,
        overcast_mix=mix,
        low_veil_weight=float(weights[0] * mix),
    )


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
