"""Small wind-driven ripples shared by the two reference renderers."""

from math import tau

import numpy as np

from outshine.materials.detail_coordinates import METRES_PER_DEGREE

WAVELENGTHS_M = np.array((0.24, 0.41, 0.69, 1.21, 2.17))
HEIGHTS_M = np.array((0.0012, 0.0028, 0.0045, 0.0082, 0.0130))
BEARING_SPREAD_DEG = np.array((-53.0, 28.0, -23.0, 7.0, 51.0))
FILTER_START = 0.70
FILTER_END = 2.10
GRAZING_COSINE = 0.01
MAX_REFLECTION_SHIFT = 0.05
REFLECTION_WARP = 0.36


def water_waves(frame, seconds, seed, weather, wind=None):
    """Pack each component as a local wave vector, phase, and metre amplitude."""
    wind = wind or {}
    reference_speed = {"overcast": 2.6, "broken-cloud": 2.2}.get(weather, 1.7)
    speed = float(wind.get("speed_m_s", reference_speed))
    bearing = float(wind.get("towards_deg", 73.0))
    if speed < 0 or not np.isfinite((speed, bearing)).all():
        raise ValueError("water wind requires a finite nonnegative speed and bearing")

    angles = np.deg2rad(bearing + BEARING_SPREAD_DEG)
    k = tau / WAVELENGTHS_M
    vectors = np.column_stack((np.sin(angles), np.cos(angles))) * k[:, None]
    # The geographic east coordinate closes exactly around the antimeridian.
    circumference = 360 * METRES_PER_DEGREE[0]
    vectors[:, 0] = tau * np.rint(vectors[:, 0] * circumference / tau) / circumference
    angular_speed = np.sqrt(9.81 * k)
    phase_seed = np.random.default_rng(seed).uniform(0, tau, len(k))
    spatial = np.remainder(vectors @ frame.origin[:2], tau)
    temporal = np.remainder(angular_speed * seconds, tau)
    phase = np.remainder(spatial - temporal + phase_seed, tau)
    amplitude = HEIGHTS_M * np.clip(speed / 1.7, 0, 2)
    return np.column_stack((vectors * frame.scale[:2], phase, amplitude))
