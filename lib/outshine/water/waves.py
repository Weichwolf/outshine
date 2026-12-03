"""Small wind-driven ripples shared by the two reference renderers."""

from dataclasses import dataclass
from math import tau
from statistics import NormalDist

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter1d

from outshine.geometry.geodesy import metres_at
from outshine.materials.detail_coordinates import METRES_PER_DEGREE
from outshine.water.connected_water import STILL_WATER

WAVELENGTH_BANDS_M = np.array((0.075, 0.135, 0.26, 0.53, 1.10, 2.65))
BAND_RMS_SLOPE = np.array((0.079, 0.064, 0.030, 0.029, 0.040))
WAVES_PER_BAND = 12
GRAVITY_WAVE_START = 2 * WAVES_PER_BAND
DEFAULT_BEARING_DEG = 73.0
GOLDEN_ANGLE = tau * (3 - np.sqrt(5)) / 2
SURFACE_TENSION_PER_DENSITY = 7.28e-5
GRAVITY = 9.81
MAX_FETCH_M = 25_000.0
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
    angular_bins = (
        np.arange(WAVES_PER_BAND)
        + 0.5
        + rng.uniform(-0.43, 0.43, (len(BAND_RMS_SLOPE), WAVES_PER_BAND))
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


def wind_parameters(weather, wind, observed_wind):
    wind = wind or {}
    reference_speed = {"overcast": 2.6, "broken-cloud": 2.2}.get(weather, 1.7)
    observed_speed = (
        reference_speed if observed_wind is None else np.hypot(*observed_wind)
    )
    speed = float(wind.get("speed_m_s", observed_speed))
    bearing = float(wind.get("towards_deg", DEFAULT_BEARING_DEG))
    if speed < 0 or not np.isfinite((speed, bearing, observed_speed)).all():
        raise ValueError("water wind requires a finite nonnegative speed and bearing")
    if observed_wind is not None and observed_speed > 0 and "towards_deg" not in wind:
        bearing = np.rad2deg(np.arctan2(*observed_wind))
    return speed, bearing


@dataclass(frozen=True)
class WaveFetch:
    length_m: float
    mean_depth_m: float
    latitude: float


def fitted_fetch(source, bodies, recipe, bearing):
    """Measure the contiguous wet segment immediately upwind of a fixed station."""
    if recipe is None:
        return None
    key = recipe["water_class"], str(recipe["source_id"])
    lon, lat = map(float, recipe["station_lon_lat"])
    depth = float(recipe["mean_depth_m"])
    if (
        key[0] not in STILL_WATER
        or not key[1]
        or not (-180 <= lon <= 180 and -90 < lat < 90 and 0 < depth <= 25)
    ):
        raise ValueError(
            "wind fetch requires a keyed still-water station and mean depth"
        )
    start = source.metric(lon, lat)[0]
    station = shapely.Point(start)
    angle = np.radians(bearing)
    east_north = np.array((np.sin(angle), np.cos(angle)))
    metric = metres_at(lat)
    local_ray = MAX_FETCH_M * east_north * source.metres / metric
    ray = shapely.LineString((start, start - local_ray))
    for body in bodies:
        if (
            (body.water_class, body.source_id) != key
            or body.profile is not None
            or body.control is not None
            or not body.footprint.contains(station)
        ):
            continue
        segments = shapely.get_parts(body.footprint.intersection(ray))
        wet = next(
            part for part in segments if part.length and part.distance(station) < 1e-7
        )
        length = wet.length * MAX_FETCH_M / np.linalg.norm(local_ray)
        # Quantize the derived distance before it controls epoch-based phases.
        return WaveFetch(round(float(length), 1), depth, lat)
    return None


def fetch_wave_energy(speed, fetch):
    """Elevation variance and peak frequency from Young and Verhagen, Eqs. 25–30."""
    if speed < 0.05 or fetch.length_m == 0:
        return 0.0, 0.0
    wind_length = speed**2 / GRAVITY
    delta = fetch.mean_depth_m / wind_length
    chi = fetch.length_m / wind_length
    a1 = np.tanh(0.493 * delta**0.75)
    a2 = np.tanh(0.331 * delta**1.01)
    energy = 0.00364 * (a1 * np.tanh(0.00313 * chi**0.57 / a1)) ** 1.74
    peak = 0.133 * (a2 * np.tanh(0.0005215 * chi**0.73 / a2)) ** -0.37
    return energy * wind_length**2, peak * GRAVITY / speed


def fetch_modes(fetch, speed, bearing, count):
    energy, peak = fetch_wave_energy(speed, fetch)
    # Integrate a broad wind-sea spectrum over logarithmic frequency strata.
    strata = (np.arange(count) + 0.5) / count
    ratio = 0.69 * (2.8 / 0.69) ** strata
    omega = tau * (peak if peak else 1.0) * ratio
    weights = ratio**-4 * np.exp(-1.25 / ratio**4)
    amplitudes = np.sqrt(2 * energy * weights / weights.sum())
    rng = np.random.default_rng(95714)
    offset = 2 * rng.permutation(strata) - 1
    angle = np.radians(bearing) + offset * np.minimum(0.70 * ratio, 1.26)
    direction = np.column_stack((np.sin(angle), np.cos(angle)))

    # Solve omega² = g k tanh(k h) for the positive root at each frequency.
    deep = omega**2 / GRAVITY
    lo = deep.copy()
    hi = deep + omega / np.sqrt(GRAVITY * fetch.mean_depth_m)
    for _ in range(28):
        k = (lo + hi) * 0.5
        high = k * np.tanh(k * fetch.mean_depth_m) >= deep
        lo = np.where(high, lo, k)
        hi = np.where(high, k, hi)
    return direction * ((lo + hi) * 0.5)[:, None], omega, amplitudes


def whitecap_parameters(waves, speed):
    """Use ocean observations as a nominal coverage prior for resolved crests."""
    if speed <= 3.3:
        return (0.0, 0.0, 0.0)
    gravity = waves[GRAVITY_WAVE_START:]
    sigma = np.linalg.norm(gravity[:, :2] * gravity[:, 3, None]) / np.sqrt(2)
    if sigma == 0:
        return (0.0, 0.0, 0.0)
    coverage = min(3.84e-6 * speed**3.41, 0.10)
    threshold = float(sigma * NormalDist().inv_cdf(1 - coverage))
    return (coverage, threshold, float(0.11 * sigma))


def water_waves(
    frame, seconds, seed, weather, wind=None, *, observed_wind=None, fetch=None
):
    """Pack each component as a local wave vector, phase, and metre amplitude."""
    wind = wind or {}
    speed, bearing = wind_parameters(weather, wind, observed_wind)

    k = tau / WAVELENGTHS_M
    if observed_wind is None or "towards_deg" in wind:
        angle = np.deg2rad(bearing)
        alignment = DIRECTIONS @ np.array((np.sin(angle), np.cos(angle)))
    else:
        observed_speed = np.hypot(*observed_wind)
        alignment = (DIRECTIONS @ observed_wind) / (observed_speed + 0.2)
    # Wind redistributes the variance within each band at fixed geographic phases.
    distribution = (1 + 0.65 * alignment).reshape(-1, WAVES_PER_BAND)
    distribution /= np.linalg.norm(distribution, axis=1, keepdims=True)
    slopes = np.sqrt(2) * BAND_RMS_SLOPE[:, None] * distribution
    vectors = DIRECTIONS * k[:, None]
    tension = np.where(WAVELENGTHS_M < 0.2, SURFACE_TENSION_PER_DENSITY, 0)
    angular_speed = np.sqrt(GRAVITY * k + tension * k**3)
    amplitude = slopes.ravel() / k * np.clip(speed / 1.7, 0, 2)
    if fetch is not None:
        capillary = GRAVITY_WAVE_START
        gravity, omega, height = fetch_modes(fetch, speed, bearing, len(k) - capillary)
        vectors[capillary:] = gravity
        vectors *= metres_at(fetch.latitude) / METRES_PER_DEGREE
        angular_speed[capillary:] = omega
        amplitude[:capillary] *= 0.65
        amplitude[capillary:] = height
    # The geographic east coordinate closes exactly around the antimeridian.
    circumference = 360 * METRES_PER_DEGREE[0]
    vectors[:, 0] = tau * np.rint(vectors[:, 0] * circumference / tau) / circumference
    phase_seed = np.random.default_rng(seed).uniform(0, tau, len(k))
    spatial = np.remainder(vectors @ frame.origin[:2], tau)
    temporal = np.remainder(angular_speed * seconds, tau)
    phase = np.remainder(spatial - temporal + phase_seed, tau)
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
