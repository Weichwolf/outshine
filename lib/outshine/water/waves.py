"""Small wind-driven ripples shared by the two reference renderers."""

from math import tau

import numpy as np
from scipy.ndimage import gaussian_filter1d

from outshine.materials.detail_coordinates import METRES_PER_DEGREE

WAVELENGTH_BANDS_M = np.array((0.075, 0.135, 0.26, 0.53, 1.10, 2.65))
BAND_RMS_SLOPE = np.array((0.079, 0.064, 0.030, 0.029, 0.040))
WAVES_PER_BAND = 12
DEFAULT_BEARING_DEG = 73.0
GOLDEN_ANGLE = tau * (3 - np.sqrt(5)) / 2
SURFACE_TENSION_PER_DENSITY = 7.28e-5
FILTER_START = 0.70
FILTER_END = 2.10
GRAZING_COSINE = 0.01
MAX_REFLECTION_SHIFT = 0.05
REFLECTION_WARP = 0.36


def _ripple_modes():
    log_edges = np.log(WAVELENGTH_BANDS_M)
    fractions = (np.arange(WAVES_PER_BAND) + 0.5) / WAVES_PER_BAND
    wavelengths = np.exp(log_edges[:-1, None] + np.diff(log_edges)[:, None] * fractions)
    # Decorrelate angular and wavelength strata to break long coherent crests.
    rng = np.random.default_rng(57915)
    angular_bins = np.arange(WAVES_PER_BAND) + 0.5 + rng.uniform(
        -0.43, 0.43, (len(BAND_RMS_SLOPE), WAVES_PER_BAND)
    )
    angular_samples = np.stack([rng.permutation(row) for row in angular_bins])
    angles = (
        np.radians(DEFAULT_BEARING_DEG)
        + GOLDEN_ANGLE * np.arange(len(BAND_RMS_SLOPE))[:, None]
        + tau * angular_samples / WAVES_PER_BAND
    )
    return wavelengths.ravel(), np.column_stack(
        (np.sin(angles.ravel()), np.cos(angles.ravel()))
    )


WAVELENGTHS_M, DIRECTIONS = _ripple_modes()


def water_waves(frame, seconds, seed, weather, wind=None, *, observed_wind=None):
    """Pack each component as a local wave vector, phase, and metre amplitude."""
    wind = wind or {}
    reference_speed = {"overcast": 2.6, "broken-cloud": 2.2}.get(weather, 1.7)
    observed_speed = (
        reference_speed if observed_wind is None else np.hypot(*observed_wind)
    )
    speed = float(wind.get("speed_m_s", observed_speed))
    bearing = float(wind.get("towards_deg", DEFAULT_BEARING_DEG))
    if speed < 0 or not np.isfinite((speed, bearing, observed_speed)).all():
        raise ValueError("water wind requires a finite nonnegative speed and bearing")

    k = tau / WAVELENGTHS_M
    if observed_wind is None or "towards_deg" in wind:
        angle = np.deg2rad(bearing)
        alignment = DIRECTIONS @ np.array((np.sin(angle), np.cos(angle)))
    else:
        alignment = (DIRECTIONS @ observed_wind) / (observed_speed + 0.2)
    # Wind redistributes the variance within each band at fixed geographic phases.
    distribution = (1 + 0.65 * alignment).reshape(-1, WAVES_PER_BAND)
    distribution /= np.linalg.norm(distribution, axis=1, keepdims=True)
    slopes = np.sqrt(2) * BAND_RMS_SLOPE[:, None] * distribution
    vectors = DIRECTIONS * k[:, None]
    # The geographic east coordinate closes exactly around the antimeridian.
    circumference = 360 * METRES_PER_DEGREE[0]
    vectors[:, 0] = tau * np.rint(vectors[:, 0] * circumference / tau) / circumference
    tension = np.where(WAVELENGTHS_M < 0.2, SURFACE_TENSION_PER_DENSITY, 0)
    angular_speed = np.sqrt(9.81 * k + tension * k**3)
    phase_seed = np.random.default_rng(seed).uniform(0, tau, len(k))
    spatial = np.remainder(vectors @ frame.origin[:2], tau)
    temporal = np.remainder(angular_speed * seconds, tau)
    phase = np.remainder(spatial - temporal + phase_seed, tau)
    amplitude = slopes.ravel() / k * np.clip(speed / 1.7, 0, 2)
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
