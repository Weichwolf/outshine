"""Small wind-driven ripples shared by the two reference renderers."""

from math import tau

import numpy as np
from scipy.ndimage import gaussian_filter1d

from outshine.materials.detail_coordinates import METRES_PER_DEGREE

WAVELENGTHS_M = np.array((0.24, 0.41, 0.69, 1.21, 2.17, 0.086, 0.132, 0.178, 0.101, 0.151))
HEIGHTS_M = np.array(
    (0.0012, 0.0028, 0.0045, 0.0082, 0.0130, 0.0010, 0.00125, 0.0015, 0.00095, 0.0016)
)
BEARING_SPREAD_DEG = np.array((-53.0, 28.0, -23.0, 7.0, 51.0, -67.0, 39.0, -11.0, -37.0, 73.0))
SURFACE_TENSION_PER_DENSITY = 7.28e-5
FILTER_START = 0.70
FILTER_END = 2.10
GRAZING_COSINE = 0.01
MAX_REFLECTION_SHIFT = 0.05
REFLECTION_WARP = 0.36


def water_waves(frame, seconds, seed, weather, wind=None, *, observed_wind=None):
    """Pack each component as a local wave vector, phase, and metre amplitude."""
    wind = wind or {}
    reference_speed = {"overcast": 2.6, "broken-cloud": 2.2}.get(weather, 1.7)
    observed_speed = (
        reference_speed if observed_wind is None else np.hypot(*observed_wind)
    )
    speed = float(wind.get("speed_m_s", observed_speed))
    bearing = float(wind.get("towards_deg", 73.0))
    if speed < 0 or not np.isfinite((speed, bearing, observed_speed)).all():
        raise ValueError("water wind requires a finite nonnegative speed and bearing")

    k = tau / WAVELENGTHS_M
    if observed_wind is None or "towards_deg" in wind:
        angles = np.deg2rad(bearing + BEARING_SPREAD_DEG)
        directions = np.column_stack((np.sin(angles), np.cos(angles)))
        heights = HEIGHTS_M
    else:
        # Changing fixed geographic wave vectors would reset phase far from the origin.
        angles = np.radians(73) + tau * np.arange(len(k)) / len(k)
        directions = np.column_stack((np.sin(angles), np.cos(angles)))
        alignment = (directions @ observed_wind) / (observed_speed + 0.2)
        heights = HEIGHTS_M * (1 + 0.65 * alignment)
        heights *= np.linalg.norm(k * HEIGHTS_M) / np.linalg.norm(k * heights)
    vectors = directions * k[:, None]
    # The geographic east coordinate closes exactly around the antimeridian.
    circumference = 360 * METRES_PER_DEGREE[0]
    vectors[:, 0] = tau * np.rint(vectors[:, 0] * circumference / tau) / circumference
    tension = np.where(WAVELENGTHS_M < 0.2, SURFACE_TENSION_PER_DENSITY, 0)
    angular_speed = np.sqrt(9.81 * k + tension * k**3)
    phase_seed = np.random.default_rng(seed).uniform(0, tau, len(k))
    spatial = np.remainder(vectors @ frame.origin[:2], tau)
    temporal = np.remainder(angular_speed * seconds, tau)
    phase = np.remainder(spatial - temporal + phase_seed, tau)
    amplitude = heights * np.clip(speed / 1.7, 0, 2)
    return np.column_stack((vectors * frame.scale[:2], phase, amplitude))


def filter_water_sky(radiance, waves):
    """Prefilter sky radiance for the full unresolved variance of the ripple slopes."""
    # Averaging cosine squared and taking the mean over two slope axes gives
    # one quarter of the summed squared slope amplitudes. Reflection doubles it.
    sigma = np.linalg.norm(waves[:, :2] * waves[:, 3, None])
    if sigma == 0:
        return radiance
    height, width, _ = radiance.shape
    latitude = np.pi * ((np.arange(height) + 0.5) / height - 0.5)
    vertical = gaussian_filter1d(radiance, sigma * height / np.pi, axis=0)
    # At grazing angles the angular spread is primarily vertical. At each row
    # the azimuth spread grows as tan(elevation) in the equirectangular map.
    order = np.arange(width // 2 + 1)
    weights = np.exp(-0.5 * (sigma * np.tan(latitude[:, None]) * order) ** 2)
    spectrum = np.fft.rfft(vertical, axis=1)
    spectrum *= weights[:, :, None]
    return np.maximum(np.fft.irfft(spectrum, n=width, axis=1), 0)
