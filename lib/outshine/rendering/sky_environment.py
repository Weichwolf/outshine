"""Shared scene-linear environment radiance and sky archives."""

from dataclasses import dataclass
from math import radians, sin

import numpy as np
from scipy.ndimage import gaussian_filter1d

from outshine.colour import V_LUMA
from outshine.weather.air_profile import EARTH_RADIUS_KM, directional_air_transmission
from outshine.weather.cloud_profile import SUN_MAP_SIZE

SKY_ENVIRONMENT_SIZE = (512, 256)
CLOUD_ENVIRONMENT_SIZE = (2048, 1024)
REFERENCE_SOLAR_IRRADIANCE = 2.5
VISUAL_SUN_MAGNITUDE = -26.74  # Johnson V at 1 AU.
V_ZERO_IRRADIANCE = REFERENCE_SOLAR_IRRADIANCE * 10 ** (0.4 * VISUAL_SUN_MAGNITUDE)
SQUARE_ARCSECOND_SR = np.deg2rad(1 / 3600) ** 2
AIRGLOW_SHELL_HEIGHT_KM = 87.0
# GAMBONS V-band zenith at 1 km, with extinction removed. PALACE RGB tint.
AIRGLOW_ZENITH_Y = 2.72405e-9
AIRGLOW_RGB_PER_Y = np.array([1.74620, 0.84633, 0.32500])
AIRGLOW_TWILIGHT_START = -sin(radians(6))
AIRGLOW_TWILIGHT_END = -sin(radians(18))


def sky_brightness_radiance(magnitude):
    """Convert a V-band brightness per square arcsecond into reference radiance."""
    if magnitude is None:
        return 0.0
    # Bound extreme inputs at the approximate brightness of the solar disk.
    return float(
        V_ZERO_IRRADIANCE * 10 ** (-0.4 * max(-10.0, magnitude)) / SQUARE_ARCSECOND_SR
    )


def apply_sky_brightness_floor(radiance, floor):
    if floor <= 0:
        return radiance
    result = radiance.copy()
    visible_sky = result[len(result) // 2 :]
    visible_sky += np.maximum(0, floor - visible_sky @ V_LUMA)[..., None]
    return result


def airglow_profile(height, eye_m, aerosol, sun_up):
    """Return a bottom-up, azimuth-independent profile of the attenuated shell."""
    fraction = np.clip(
        (sun_up - AIRGLOW_TWILIGHT_START)
        / (AIRGLOW_TWILIGHT_END - AIRGLOW_TWILIGHT_START),
        0,
        1,
    )
    altitude_km = max(0.0, eye_m * 0.001)
    if fraction == 0 or altitude_km >= AIRGLOW_SHELL_HEIGHT_KM:
        return np.zeros((height, 3), dtype="f4")
    # The same curved shells and geometric horizon as the reference atmosphere.
    vertical = np.sin(np.pi * ((np.arange(height) + 0.5) / height - 0.5))
    radius_ratio = (EARTH_RADIUS_KM + altitude_km) / (
        EARTH_RADIUS_KM + AIRGLOW_SHELL_HEIGHT_KM
    )
    slant = 1 / np.sqrt(1 - radius_ratio**2 * (1 - vertical**2))
    night = fraction**2 * (3 - 2 * fraction)
    transmission = directional_air_transmission(eye_m, vertical, aerosol)
    return (
        (AIRGLOW_ZENITH_Y * night * slant[:, None]) * AIRGLOW_RGB_PER_Y * transmission
    ).astype("f4")


def scene_sky_radiance(environment, world, config):
    """Use the same sky radiance for camera, diffuse light and reflections."""
    radiance = environment.radiance
    scale = config.get("airglow_scale", 1.0)
    cloud = environment.cloud_transmission
    if (
        scale > 0
        and world.sun[2] < AIRGLOW_TWILIGHT_START
        and (not world.clouds or cloud is not None)
    ):
        profile = airglow_profile(
            len(radiance),
            world.eye[2] + world.frame.datum,
            world.aerosol_extinction,
            world.sun[2],
        )
        glow = scale * profile[:, None, :]
        radiance = radiance + (glow if cloud is None else glow * cloud)
    floor = sky_brightness_radiance(config.get("sky_brightness_mag_arcsec2"))
    return apply_sky_brightness_floor(radiance, floor)


@dataclass(frozen=True)
class SkyEnvironment:
    radiance: np.ndarray
    cloud_sun: float
    cloud_sun_map: np.ndarray | None = None
    cloud_moon: float = 1.0
    cloud_transmission: np.ndarray | None = None
    lunar_irradiance: float | None = None
    airlight_radiance: np.ndarray | None = None


def terrain_airlight(environment, eye_m):
    """Read the atmospheric lookup or estimate airlight from a legacy sky."""
    if environment.airlight_radiance is not None:
        return environment.airlight_radiance
    radiance = environment.radiance
    height, width = radiance.shape[:2]
    radius = EARTH_RADIUS_KM + max(10.0, eye_m) * 0.001
    horizon = -np.arccos(EARTH_RADIUS_KM / radius)
    first_sky = int(np.ceil((0.5 + horizon / np.pi) * height - 0.5))
    sky_rows = int(np.ceil(5 * height / 180))
    # Average a sky-side strip so individual horizon clouds do not leave
    # vertical streaks when extrapolated over the lower hemisphere.
    strip = radiance[first_sky:first_sky + sky_rows]
    horizon_light = gaussian_filter1d(strip.mean(axis=0), width * (4 / 360), axis=0, mode="wrap")
    factor = np.arange(sky_rows, dtype=np.float32)[:, None, None] / sky_rows
    factor = factor**2 * (3 - 2 * factor)
    airlight = radiance.copy()
    airlight[:first_sky] = horizon_light
    airlight[first_sky:first_sky + sky_rows] = horizon_light + factor * (strip - horizon_light)
    return airlight


@dataclass(frozen=True)
class CameraSkyImage:
    radiance: np.ndarray  # RGB, row zero at the bottom.
    direction: np.ndarray
    right: np.ndarray  # Axes scaled to the gnomonic texture projection.
    up: np.ndarray


def environment_path(directory, place):
    return directory / f"{place['id']}-sky.npz"


def save_environment(
    path,
    radiance,
    sun,
    eye_m,
    *,
    aerosol=0.0,
    clouds=None,
    cloud_sun=1.0,
    cloud_sun_map=None,
    moon=None,
    cloud_moon=1.0,
    cloud_transmission=None,
    lunar_irradiance=None,
    airlight_radiance=None,
):
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(
        path,
        radiance=radiance,
        sun_enu=sun,
        eye_m=eye_m,
        aerosol=aerosol,
        clouds=clouds.archive_key if clouds else (),
        cloud_sun=cloud_sun,
        **({"cloud_sun_map": cloud_sun_map} if cloud_sun_map is not None else {}),
        **({"moon_enu": moon, "cloud_moon": cloud_moon} if moon is not None else {}),
        **(
            {"lunar_irradiance": lunar_irradiance}
            if lunar_irradiance is not None
            else {}
        ),
        **(
            {"cloud_transmission": cloud_transmission}
            if cloud_transmission is not None
            else {}
        ),
        **({"airlight_radiance": airlight_radiance} if airlight_radiance is not None else {}),
    )


def load_environment(
    path, sun, eye_m, *, aerosol=0.0, clouds=None, moon=None, lunar_irradiance=None
):
    with np.load(path, allow_pickle=False) as sky:
        radiance = sky["radiance"]
        saved_sun = sky["sun_enu"]
        if (
            saved_sun.shape != (3,)
            or not np.allclose(saved_sun, sun, rtol=0, atol=1e-6)
            or not np.isclose(sky["eye_m"].item(), eye_m, rtol=0, atol=0.01)
        ):
            raise ValueError(f"{path}: sky sun or eye altitude differs from this view")
        saved_aerosol = np.asarray(sky.get("aerosol", 0.0))
        if saved_aerosol.shape or not np.isclose(
            saved_aerosol, aerosol, rtol=0, atol=1e-7
        ):
            raise ValueError(f"{path}: sky aerosol extinction differs from this view")
        expected_clouds = np.array(clouds.archive_key if clouds else ())
        saved_clouds = np.asarray(sky.get("clouds", ()))
        if (
            clouds
            and saved_clouds.shape == expected_clouds.shape
            and saved_clouds[0] == 1
        ):
            # The first revision differs in cloud radiance and shares its density field.
            expected_clouds[0] = 1
        if saved_clouds.shape != expected_clouds.shape or not np.allclose(
            saved_clouds, expected_clouds, rtol=0, atol=1e-7
        ):
            raise ValueError(f"{path}: sky cloud recipe differs from this view")
        saved_sun_fraction = np.asarray(sky.get("cloud_sun", np.nan if clouds else 1.0))
        if saved_sun_fraction.shape or not 0.0 <= saved_sun_fraction <= 1.0:
            raise ValueError(f"{path}: expected a finite solar transmission fraction")
        cloud_sun = saved_sun_fraction.item()
        saved_moon = sky.get("moon_enu")
        if (
            moon is not None
            and saved_moon is not None
            and (
                saved_moon.shape != (3,)
                or not np.allclose(saved_moon, moon, rtol=0, atol=1e-6)
            )
        ):
            raise ValueError(f"{path}: sky moon differs from this view")
        lunar_flux = sky.get("lunar_irradiance")
        if lunar_flux is not None:
            if (
                lunar_flux.shape
                or not np.isfinite(lunar_flux)
                or lunar_flux < 0
                or saved_moon is None
                or saved_moon.shape != (3,)
                or not np.isfinite(saved_moon).all()
            ):
                raise ValueError(f"{path}: expected lunar sky irradiance and direction")
            lunar_flux = lunar_flux.item()
            if lunar_irradiance is not None and not np.isclose(
                lunar_flux, lunar_irradiance, rtol=1e-6, atol=1e-13
            ):
                raise ValueError(f"{path}: lunar sky irradiance differs from this view")
        # Older cloudy archives have no measured transmission toward the Moon.
        saved_moon_fraction = np.asarray(sky.get("cloud_moon", 0.0 if clouds else 1.0))
        if saved_moon_fraction.shape or not 0.0 <= saved_moon_fraction <= 1.0:
            raise ValueError(f"{path}: expected a finite lunar transmission fraction")
        cloud_sun_map = sky.get("cloud_sun_map")
        map_shape = (SUN_MAP_SIZE, SUN_MAP_SIZE)
        if clouds and len(clouds.bands) > 1:
            map_shape += (len(clouds.bands),)
        if cloud_sun_map is not None and (
            clouds is None
            or cloud_sun_map.shape != map_shape
            or cloud_sun_map.dtype != np.float32
            or not np.isfinite(cloud_sun_map).all()
            or (cloud_sun_map < 0).any()
            or (cloud_sun_map > 1).any()
        ):
            raise ValueError(f"{path}: expected a finite cloud solar transmission map")
        cloud_transmission = sky.get("cloud_transmission")
        if cloud_transmission is not None and (
            clouds is None
            or cloud_transmission.shape != (*CLOUD_ENVIRONMENT_SIZE[::-1], 1)
            or cloud_transmission.dtype != np.float32
            or not np.isfinite(cloud_transmission).all()
            or (cloud_transmission < 0).any()
            or (cloud_transmission > 1).any()
        ):
            raise ValueError(
                f"{path}: expected a finite angular cloud transmission map"
            )
        airlight_radiance = sky.get("airlight_radiance")
        if airlight_radiance is not None and (
            airlight_radiance.shape != (*SKY_ENVIRONMENT_SIZE[::-1], 3)
            or airlight_radiance.dtype != np.float32
            or not np.isfinite(airlight_radiance).all()
            or (airlight_radiance < 0).any()
        ):
            raise ValueError(f"{path}: expected finite scene-linear RGB airlight")
    size = CLOUD_ENVIRONMENT_SIZE if clouds else SKY_ENVIRONMENT_SIZE
    if (
        radiance.shape != (*size[::-1], 3)
        or radiance.dtype != np.float32
        or not np.isfinite(radiance).all()
        or (radiance < 0).any()
    ):
        raise ValueError(f"{path}: expected finite scene-linear RGB sky radiance")
    return SkyEnvironment(
        radiance,
        cloud_sun,
        cloud_sun_map,
        saved_moon_fraction.item(),
        cloud_transmission,
        lunar_flux,
        airlight_radiance,
    )


def diffuse_coefficients(radiance):
    """Project the environment and apply the Lambert kernel divided by pi."""
    height, width, _ = radiance.shape
    longitude = np.pi - 2 * np.pi * (np.arange(width) + 0.5) / width
    edges = np.linspace(-np.pi / 2, np.pi / 2, height + 1)
    latitude = (edges[1:] + edges[:-1]) * 0.5
    # The nine harmonics share five longitude factors. Integrate those
    # along each row before applying latitude and pixel solid angle.
    u, v = np.cos(longitude), np.sin(longitude)
    factors = np.stack((np.ones_like(u), v, u, u * v, u * u - v * v))
    # Bound the temporary float64 conversion of the RGB archive.
    moments = np.empty((height, 5, 3))
    for start in range(0, height, 32):
        rows = slice(start, start + 32)
        moments[rows] = factors @ radiance[rows]
    dc, y, x, xy, difference = np.moveaxis(moments, 1, 0)
    z, c = np.sin(latitude), np.cos(latitude)
    solid_angle = (2 * np.pi / width) * np.diff(np.sin(edges))
    horizontal = solid_angle * c
    coefficients = np.stack(
        (
            0.2820947918 * (solid_angle @ dc),
            0.4886025119 * (horizontal @ y),
            0.4886025119 * ((solid_angle * z) @ dc),
            0.4886025119 * (horizontal @ x),
            1.092548431 * ((horizontal * c) @ xy),
            1.092548431 * ((horizontal * z) @ y),
            0.3153915653 * ((solid_angle * (3 * z * z - 1)) @ dc),
            1.092548431 * ((horizontal * z) @ x),
            0.5462742153 * ((horizontal * c) @ difference),
        )
    )
    kernel = np.array([1, 2 / 3, 2 / 3, 2 / 3, 1 / 4, 1 / 4, 1 / 4, 1 / 4, 1 / 4])
    return (coefficients * kernel[:, None]).astype("f4")


def sample_radiance(radiance, directions):
    """Bilinear lookup in the shared east/north/up equirectangular archive."""
    height, width, _ = radiance.shape
    east, north, up = np.asarray(directions).T
    longitude = np.where(east**2 + north**2 > 1e-10, np.arctan2(north, east), 0)
    u = (0.5 - longitude / (2 * np.pi)) * width - 0.5
    v = np.clip(
        (0.5 + np.arcsin(np.clip(up, -1, 1)) / np.pi) * height - 0.5,
        0,
        height - 1,
    )
    x, y = np.floor(u).astype(int), np.floor(v).astype(int)
    s, t = (u - x)[:, None], (v - y)[:, None]
    left, right = x % width, (x + 1) % width
    upper = np.minimum(y + 1, height - 1)
    bottom = (1 - s) * radiance[y, left] + s * radiance[y, right]
    top = (1 - s) * radiance[upper, left] + s * radiance[upper, right]
    return (1 - t) * bottom + t * top


def cloud_veil_radiance(radiance):
    """Estimate low-cloud airlight from the shared sky just above the horizon."""
    azimuth = np.arange(8) * (np.pi / 4)
    elevation = np.deg2rad(5)
    directions = np.column_stack(
        (
            np.cos(elevation) * np.cos(azimuth),
            np.cos(elevation) * np.sin(azimuth),
            np.full(8, np.sin(elevation)),
        )
    )
    return tuple(sample_radiance(radiance, directions).mean(axis=0))
