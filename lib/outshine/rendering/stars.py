"""Shared photometric star layer for the reference cameras."""

from functools import lru_cache

import numpy as np

from outshine.rendering.sky_environment import CameraSkyImage, sample_radiance
from outshine.rendering.water_reflection import camera_axes
from outshine.weather.air_profile import EARTH_RADIUS_KM, direct_sun_transmission
from outshine.world.stars import hipparcos_catalog, stellar_directions

SIZE = (1280, 720)
LUMA = np.array([0.2126, 0.7152, 0.0722])
PRISTINE_SKY_MAG = 22.0  # Visual magnitudes per square arcsecond.
TWILIGHT_START_DEG = 4.0
NIGHT_LIMIT_MAG = 6.8
# Integrated point brightness for Johnson V=0 in the reference display exposure.
ZERO_MAGNITUDE_FLUX = 0.60


def _smoothstep(value):
    t = np.clip(value, 0, 1)
    return t * t * (3 - 2 * t)


def _flux(magnitude):
    return 10 ** (-0.4 * magnitude)


@lru_cache(maxsize=1)
def _catalog_colors():
    # Approximate temperatures from Johnson B-V, then sample a Planck spectrum
    # in broad RGB bands. Use a Sun-like spectrum as the reference white.
    bv = np.clip(hipparcos_catalog()["bv"], -0.35, 2.5)
    temperature = 4600 * (1 / (0.92 * bv + 1.7) + 1 / (0.92 * bv + 0.62))
    bands = np.array([610e-9, 550e-9, 460e-9])
    c2 = 0.01438776877
    rgb = np.expm1(c2 / (bands * 5772)) / np.expm1(c2 / (bands * temperature[:, None]))
    return rgb / (rgb @ LUMA)[:, None]


def _air_transmission(height_m, vertical, aerosol):
    radius = EARTH_RADIUS_KM + max(height_m, 0) / 1000
    horizon = -np.rad2deg(np.arccos(EARTH_RADIUS_KM / radius))
    altitudes = np.r_[
        np.linspace(horizon, 6, 37), np.arange(8, 26, 2), np.arange(26, 90, 4), 90
    ]
    directions = np.sin(np.deg2rad(altitudes))
    samples = np.array(
        [direct_sun_transmission(height_m, v, aerosol) for v in directions]
    )
    return np.stack(
        [np.interp(vertical, directions, band, left=0.0) for band in samples.T], axis=1
    )


def _splat(points, flux, size=SIZE):
    """Conserve integrated RGB flux across subpixel point-spread kernels."""
    width, height = size
    offsets = np.arange(-2, 4)
    xx = np.floor(points[:, 0] - 0.5).astype(int)[:, None] + offsets
    yy = np.floor(points[:, 1] - 0.5).astype(int)[:, None] + offsets
    wx = np.exp(-0.5 * ((xx + 0.5 - points[:, 0, None]) / 0.55) ** 2)
    wy = np.exp(-0.5 * ((yy + 0.5 - points[:, 1, None]) / 0.55) ** 2)
    weights = wy[:, :, None] * wx[:, None, :]
    weights /= weights.sum(axis=(1, 2), keepdims=True)
    pixels = np.zeros((height, width, 3), dtype=np.float32)
    valid = (
        (xx[:, None, :] >= 0)
        & (xx[:, None, :] < width)
        & (yy[:, :, None] >= 0)
        & (yy[:, :, None] < height)
    )
    rows = np.broadcast_to(yy[:, :, None], valid.shape)
    cols = np.broadcast_to(xx[:, None, :], valid.shape)
    np.add.at(
        pixels,
        (rows[valid], cols[valid]),
        (weights[..., None] * flux[:, None, None, :])[valid],
    )
    return pixels


def visible_stars(world, environment=None, *, sky_brightness=None):
    depression = -np.rad2deg(np.arcsin(world.sun[2]))
    if depression <= TWILIGHT_START_DEG:
        return None
    cloud = environment.cloud_transmission if environment is not None else None
    if world.clouds and cloud is None:
        return None

    celestial = world.celestial
    moon = celestial.moon
    catalog = hipparcos_catalog()
    directions = stellar_directions(celestial.astrom, catalog)
    right, up = camera_axes(world.look)
    forward = directions @ world.look
    half = np.array(SIZE) / 2
    offset = world.focal * np.column_stack((directions @ right, directions @ up))
    moon_cosine = directions @ moon.direction
    inside = (forward > 0) & (np.abs(offset) < (half + 3) * forward[:, None]).all(
        axis=1
    )
    inside &= moon_cosine < np.cos(moon.angular_radius_rad)
    index = np.flatnonzero(inside)
    if not len(index):
        return None

    local = directions[index]
    air = _air_transmission(
        world.eye[2] + world.source.datum, local[:, 2], world.aerosol_extinction
    )
    tint = _catalog_colors()[index] * air
    if cloud is not None:
        tint *= sample_radiance(cloud, local)
    transmission = tint @ LUMA
    magnitudes = catalog["magnitude"][index]
    observed = magnitudes - 2.5 * np.log10(np.maximum(transmission, 1e-12))

    twilight = 8.4 * (
        1 - _smoothstep((depression - TWILIGHT_START_DEG) / (18 - TWILIGHT_START_DEG))
    )
    urban = (
        0.0
        if sky_brightness is None
        else 0.5 * max(0, PRISTINE_SKY_MAG - sky_brightness)
    )
    moonlight = (1.2 + 1.8 * np.maximum(moon_cosine[index], 0) ** 2) * (
        np.sqrt(max(0, moon.direction[2])) * celestial.lunar_illuminated_fraction**2
    )
    if cloud is not None:
        moonlight *= environment.cloud_moon
    penalty = twilight + urban + moonlight
    visibility = _smoothstep(NIGHT_LIMIT_MAG - penalty - observed + 0.5)
    keep = visibility > 0
    if not np.any(keep):
        return None

    index = index[keep]
    points = half + offset[index] / forward[index, None]
    flux = (
        ZERO_MAGNITUDE_FLUX
        * _flux(magnitudes[keep] + 0.7 * penalty[keep])
        * visibility[keep]
    )
    layer = _splat(points, flux[:, None] * tint[keep])
    return CameraSkyImage(
        layer, world.look, right * world.focal / SIZE[0], up * world.focal / SIZE[1]
    )
