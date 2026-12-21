"""Shared photometric star layer for the reference cameras."""

from functools import lru_cache

import numpy as np

from outshine.rendering.sky_environment import (
    V_LUMA,
    V_ZERO_IRRADIANCE,
    CameraSkyImage,
    sample_radiance,
)
from outshine.rendering.water_reflection import camera_axes
from outshine.weather.air_profile import directional_air_transmission
from outshine.world.stars import hipparcos_catalog, stellar_directions

SIZE = (1280, 720)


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
    return rgb / (rgb @ V_LUMA)[:, None]


def _pixel_solid_angle(x, y, focal):
    """Solid angle of a unit pixel with the given camera-plane lower corner."""

    def corner(x, y):
        return np.arctan2(x * y, focal * np.hypot(focal, np.hypot(x, y)))

    area = corner(x + 1, y + 1) - corner(x, y + 1) - corner(x + 1, y) + corner(x, y)
    # The Jacobian at the pixel centre also covers cancellation at extreme angles.
    centre_distance = np.hypot(focal, np.hypot(x + 0.5, y + 0.5))
    return np.where(
        area > 16 * np.finfo(float).eps,
        area,
        (focal / centre_distance) / centre_distance**2,
    )


def _kernel(points):
    offsets = np.arange(-2, 4)
    xx = np.floor(points[:, 0] - 0.5).astype(int)[:, None] + offsets
    yy = np.floor(points[:, 1] - 0.5).astype(int)[:, None] + offsets
    wx = np.exp(-0.5 * ((xx + 0.5 - points[:, 0, None]) / 0.55) ** 2)
    wy = np.exp(-0.5 * ((yy + 0.5 - points[:, 1, None]) / 0.55) ** 2)
    return xx, yy, wx, wy


def _splat(points, flux, focal, size=SIZE):
    """Deposit irradiance through a subpixel PSF, then divide by pixel solid angle."""
    width, height = size
    xx, yy, wx, wy = _kernel(points)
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
    area = _pixel_solid_angle(cols[valid] - width / 2, rows[valid] - height / 2, focal)
    np.add.at(
        pixels,
        (rows[valid], cols[valid]),
        (weights[..., None] * flux[:, None, None, :])[valid] / area[:, None],
    )
    return pixels


def star_samples(world, environment, directions=None):
    """Camera-plane positions and attenuated flux in catalogue order."""
    cloud = environment.cloud_transmission if environment is not None else None
    if world.clouds and cloud is None:
        return None

    celestial = world.celestial
    moon = celestial.moon
    catalog = hipparcos_catalog()
    if directions is None:
        directions = stellar_directions(celestial.astrom, catalog)
    right, up = camera_axes(world.look)
    forward = directions @ world.look
    half = np.array(SIZE) / 2
    x = world.focal * (directions @ right)
    y = world.focal * (directions @ up)
    # Include the kernel fringe, but only assemble pixel pairs for survivors.
    inside = (abs(x) < (half[0] + 3) * forward) & (abs(y) < (half[1] + 3) * forward)
    inside &= (directions @ moon.direction) < np.cos(moon.angular_radius_rad)
    index = np.flatnonzero(inside)
    if not len(index):
        return None

    local = directions[index]
    air = directional_air_transmission(
        world.eye[2] + world.frame.datum, local[:, 2], world.aerosol_extinction
    )
    tint = _catalog_colors()[index] * air
    if cloud is not None:
        tint *= sample_radiance(cloud, local)
    keep = np.any(tint > 0, axis=1)
    if not np.any(keep):
        return None

    index = index[keep]
    points = half + np.column_stack((x[index], y[index])) / forward[index, None]
    flux = V_ZERO_IRRADIANCE * _flux(catalog["magnitude"][index])
    return points, flux[:, None] * tint[keep]


def visible_stars(world, environment=None):
    samples = star_samples(world, environment)
    if samples is None:
        return None
    right, up = camera_axes(world.look)
    layer = _splat(*samples, world.focal)
    return CameraSkyImage(
        layer, world.look, right * world.focal / SIZE[0], up * world.focal / SIZE[1]
    )
