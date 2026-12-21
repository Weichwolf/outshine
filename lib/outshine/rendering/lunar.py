"""One scene-linear lunar disk for the GLSL and Blender reference skies."""

from functools import lru_cache
from io import BytesIO
from math import acos, asin, atan2, cos, degrees, hypot, pi, sin, tan
from pathlib import Path

import erfa
import numpy as np
from jplephem.daf import DAF
from jplephem.pck import PCK
from PIL import Image

from outshine.rendering.sky_environment import (
    REFERENCE_SOLAR_IRRADIANCE,
    CameraSkyImage,
)
from outshine.sources.tiles import pinned_snapshot
from outshine.weather.air_profile import direct_sun_transmission
from outshine.world.celestial import AU_KM

MOON_KIT = "https://assets.science.nasa.gov/content/dam/science/cds/svs/a000000/a004700/a004720/"
COLOR = {
    "url": MOON_KIT + "lroc_color_2k.jpg",
    "sha256": "f7130a1822681fa7512d7dcfd40db8c10b9ba4f06777910348698260ed7a2170",
}
ELEVATION = {
    "url": MOON_KIT + "ldem_4_uint.tif",
    "sha256": "e6668bec27fc9b8fbb02d198c7ddfb08eedeeb790167b494f95e6b34201da05e",
}
ORIENTATION = {
    "url": "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/pck/moon_pa_de440_200625.bpc",
    "sha256": "60cd55aa401ea2ea97360636f567554bfe4e37bb829f901b4460a455dfaf783f",
}
# Principal axes to mean Earth frame, from JPL NAIF moon_de440_250416.tf.
_FRAME_ANGLES = np.deg2rad(np.array([67.8526, 78.6944, 0.2785]) / 3600)
MEAN_LUNAR_DISTANCE_KM = 384_400.0
# Full Moon and Sun differ by approximately 14 Johnson V magnitudes.
FULL_MOON_TO_SUN = 10 ** (-0.4 * 14)


def _unit(vector):
    return vector / np.linalg.norm(vector, axis=-1, keepdims=True)


def lunar_irradiance(celestial):
    """Normal irradiance outside the atmosphere in reference scene units."""
    fraction = celestial.lunar_illuminated_fraction
    phase = degrees(acos(2 * fraction - 1))
    # Krisciunas and Schaefer (1991), disk-integrated V-band phase law.
    phase_magnitudes = 0.026 * phase + 4e-9 * phase**4
    taper = min(1.0, fraction / 0.01)
    distance = celestial.moon.distance_au * AU_KM
    return (
        REFERENCE_SOLAR_IRRADIANCE
        * FULL_MOON_TO_SUN
        * celestial.solar_irradiance_scale
        * (MEAN_LUNAR_DISTANCE_KM / distance) ** 2
        * 10 ** (-0.4 * phase_magnitudes)
        * taper
    )


def lunar_air_transmission(world):
    return np.asarray(
        direct_sun_transmission(
            world.eye[2] + world.frame.datum,
            world.celestial.moon.direction[2],
            world.aerosol_extinction,
        )
    )


def direct_moonlight(world, cloud_transmission):
    return (
        lunar_irradiance(world.celestial)
        * cloud_transmission
        * lunar_air_transmission(world)
    )


def reflected_moon_parameters(moon, focal, irradiance):
    """Mean radiance and a narrow antialiasing interval for the reflected disk."""
    radius = moon.angular_radius_rad
    pixel = 0.5 / focal
    edge = cos(radius + pixel), cos(max(0.0, radius - pixel))
    return edge, irradiance / (pi * sin(radius) ** 2)


@lru_cache(maxsize=1)
def _orientation_kernel(cache):
    return PCK(DAF(BytesIO(pinned_snapshot(ORIENTATION, cache))))


def lunar_rotation(emission_tdb, cache):
    """Rotate ICRF vectors into the east-positive lunar mean Earth frame."""
    day, fraction = emission_tdb
    kernel = _orientation_kernel(Path(cache).resolve())
    for segment in kernel.segments:
        if (
            segment.body == 31008
            and segment.initial_jd <= day + fraction <= segment.final_jd
        ):
            return _mean_earth_rotation(
                segment.compute(day, fraction, derivative=False)
            )
    raise ValueError("lunar epoch is outside the DE440 orientation kernel")


def _mean_earth_rotation(angles):
    ra, dec, w = angles
    axes = erfa.rz(w, erfa.rx(dec, erfa.rz(ra, np.eye(3))))
    phi, theta, psi = _FRAME_ANGLES
    return erfa.rx(-psi, erfa.ry(-theta, erfa.rz(-phi, axes)))


@lru_cache(maxsize=1)
def _maps(cache):
    with Image.open(BytesIO(pinned_snapshot(COLOR, cache))) as image:
        srgb = np.asarray(image.convert("RGB"), dtype=np.float32) / 255
    color = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    with Image.open(BytesIO(pinned_snapshot(ELEVATION, cache))) as image:
        radius = 1727.4 + np.asarray(image, dtype=np.float32) * 0.0005
    return color, radius


def _coordinates(points):
    x, y, z = points.T
    return np.arctan2(y, x), np.arctan2(z, np.hypot(x, y))


def _sample(field, longitude, latitude):
    height, width = field.shape[:2]
    u = (longitude / (2 * np.pi) + 0.5) * width - 0.5
    v = np.clip((0.5 - latitude / np.pi) * height - 0.5, 0, height - 1)
    left, top = np.floor(u).astype(int), np.floor(v).astype(int)
    right, bottom = (left + 1) % width, np.minimum(top + 1, height - 1)
    dx, dy = u - left, v - top
    left %= width
    if field.ndim == 3:
        dx, dy = dx[:, None], dy[:, None]
    a = field[top, left] * (1 - dx) + field[top, right] * dx
    b = field[bottom, left] * (1 - dx) + field[bottom, right] * dx
    return a * (1 - dy) + b * dy


def _above_surface(points, radius):
    return np.linalg.norm(points, axis=1) - _sample(radius, *_coordinates(points))


def _surface_hits(origin, rays, radius):
    along = -(rays @ origin)
    impact2 = np.sum(np.cross(rays, origin) ** 2, axis=1)
    # Keep rounding at the sampled extrema inside the search shell.
    outer2 = (float(radius.max()) + 0.0001) ** 2 - impact2
    pixels = np.flatnonzero(outer2 > 0)
    rays, along, impact2 = rays[pixels], along[pixels], impact2[pixels]
    half_chord = np.sqrt(outer2[pixels])
    start = along - half_chord
    inner2 = (float(radius.min()) - 0.0001) ** 2 - impact2
    finish = along + np.where(inner2 > 0, -np.sqrt(np.maximum(inner2, 0)), half_chord)
    step = (finish - start) / 24
    first_hit = np.full(len(rays), np.nan)
    pending = np.arange(len(rays))
    for index in range(1, 25):
        distance = start[pending] + index * step[pending]
        points = origin + distance[:, None] * rays[pending]
        hit = _above_surface(points, radius) <= 0
        first_hit[pending[hit]] = distance[hit]
        pending = pending[~hit]
        if not len(pending):
            break
    hits = np.isfinite(first_hit)
    rays, high = rays[hits], first_hit[hits]
    low = high - step[hits]
    for _ in range(8):
        mid = 0.5 * (low + high)
        outside = _above_surface(origin + mid[:, None] * rays, radius) > 0
        low = np.where(outside, mid, low)
        high = np.where(outside, high, mid)
    return pixels[hits], origin + high[:, None] * rays, rays


def _normals(points, radius, longitude, latitude):
    radial = _unit(points)
    lon_step = 2 * np.pi / radius.shape[1]
    lat_step = np.pi / radius.shape[0]
    east = np.stack(
        (-np.sin(longitude), np.cos(longitude), np.zeros_like(longitude)), 1
    )
    north = np.cross(radial, east)
    reach = np.linalg.norm(points, axis=1)
    east_slope = (
        _sample(radius, longitude + lon_step, latitude)
        - _sample(radius, longitude - lon_step, latitude)
    ) / (2 * reach * lon_step * np.maximum(np.cos(latitude), np.sin(lat_step)))
    north_slope = (
        _sample(radius, longitude, latitude + lat_step)
        - _sample(radius, longitude, latitude - lat_step)
    ) / (2 * reach * lat_step)
    return _unit(radial - east_slope[:, None] * east - north_slope[:, None] * north)


def _relief_shadow(points, sun, radius):
    projected = points @ sun
    remaining2 = float(radius.max()) ** 2 - np.sum(np.cross(points, sun) ** 2, axis=1)
    escape = np.sqrt(np.maximum(remaining2, 0)) - projected
    shadow = np.zeros(len(points), dtype=bool)
    pending = np.flatnonzero(escape > 2.0)
    # About half a LOLA texel near the lunar equator.
    for distance in range(2, int(escape.max(initial=0)) + 1, 4):
        pending = pending[escape[pending] >= distance]
        if not len(pending):
            break
        blocked = _above_surface(points[pending] + distance * sun, radius) < -0.05
        shadow[pending[blocked]] = True
        pending = pending[~blocked]
    return shadow


def project_lunar_surface(celestial, cache, transmission, *, size=256):
    moon, geometry = celestial.moon, celestial.lunar_geometry
    cache = Path(cache).resolve()
    rotation = lunar_rotation(geometry.emission_tdb, cache)
    observer = rotation @ geometry.toward_observer
    sun = rotation @ geometry.toward_sun
    right = np.cross(moon.direction, [0.0, 0.0, 1.0])
    right = _unit(right) if np.linalg.norm(right) > 1e-10 else np.array([1.0, 0.0, 0.0])
    up = np.cross(right, moon.direction)
    east = rotation @ geometry.enu_to_icrf @ right
    east = _unit(east - (east @ observer) * observer)
    north = np.cross(observer, east)

    color, radius = _maps(cache)
    distance = moon.distance_au * AU_KM
    tangent = tan(asin(float(radius.max()) / distance))
    axis = tangent * ((2 * np.arange(size) + 1) / size - 1)
    x, y = np.meshgrid(axis, axis)
    rays = _unit(x.ravel()[:, None] * east + y.ravel()[:, None] * north - observer)
    pixels, points, rays = _surface_hits(distance * observer, rays, radius)
    longitude, latitude = _coordinates(points)
    normal = _normals(points, radius, longitude, latitude)
    incidence = np.maximum(normal @ sun, 0.0)
    emission = np.maximum(np.sum(normal * -rays, axis=1), 0.0)
    sunlit = np.flatnonzero(incidence > 0)
    incidence[sunlit[_relief_shadow(points[sunlit], sun, radius)]] = 0.0
    # Retain the mapped Lommel–Seeliger surface contrast and normalize its
    # projected V-band flux to the same phase law as the directional light.
    phase = 2 * incidence / np.maximum(incidence + emission, 1e-12)
    colours = _sample(color, longitude, latitude) * phase[:, None]
    angular_area = (2 * tangent / size) ** 2 * (rays @ observer) ** 4
    disk_flux = angular_area @ (colours @ [0.2126, 0.7152, 0.0722])
    radiance = np.zeros((size * size, 3), dtype=np.float32)
    if disk_flux > 0:
        radiance[pixels] = (
            colours * (lunar_irradiance(celestial) / disk_flux) * transmission
        )
    return CameraSkyImage(
        radiance.reshape(size, size, 3),
        moon.direction,
        right / (2 * tangent),
        up / (2 * tangent),
    )


def visible_lunar_image(world, cache, cloud_moon=1.0, *, all_directions=False):
    celestial = world.celestial
    moon = celestial.moon
    if cloud_moon <= 0 or (not all_directions and moon.direction @ world.look < cos(
        atan2(hypot(640, 360), world.focal) + 1.01 * moon.angular_radius_rad
    )):
        return None
    air = lunar_air_transmission(world)
    if max(air) > 0:
        return project_lunar_surface(celestial, cache, cloud_moon * air)
    return None
