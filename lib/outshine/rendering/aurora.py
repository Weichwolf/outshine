"""Project field-aligned auroral emission through the common Python sky."""

import numpy as np

from outshine.geometry.geodesy import axes, ecef
from outshine.rendering.sky_environment import CameraSkyImage, sample_radiance
from outshine.rendering.water_reflection import camera_axes
from outshine.weather.air_profile import directional_air_transmission
from outshine.weather.geomagnetic import dipole_north, oval_boundaries

_EARTH_KM = 6371.2  # IGRF reference sphere.
_REFERENCE_HEIGHT_KM = 110.0
_SIZE = (640, 360)
# Linear RGB reference colours for O I 557.7 nm, O I 630.0 nm and N2+ 427.8 nm.
_GREEN = np.array([0.14, 1.0, 0.21])
_RED = np.array([1.0, 0.035, 0.075])
_VIOLET = np.array([0.28, 0.12, 1.0])


def _smoothstep(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def _unit(v):
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def _gaussian(value, centre, width):
    return np.exp(-0.5 * ((value - centre) / width) ** 2)


def _emission(height, magnetic_lat, magnetic_lon, daylight, activity, time):
    red_edge, green_centre = oval_boundaries(activity, daylight)
    storm = _smoothstep((-activity.dst_nt - 110) / 220)
    phase = magnetic_lon - time / 45000
    # Longitudinal folds and faster fine structure move together along the oval.
    fold = 0.75 * np.sin(9 * phase) + 0.4 * np.sin(23 * phase + time / 410)
    folds = magnetic_lat - green_centre - fold
    columns = (
        0.07
        + 0.93
        * (0.5 + 0.5 * np.sin(187 * phase + 2.5 * np.sin(17 * phase - time / 310))) ** 2
    )
    curtain = (
        _gaussian(folds, 0.0, 0.35)
        + 0.45 * _gaussian(folds, 2.0, 0.48)
        + 0.32 * _gaussian(folds, -2.25, 0.40)
    ) * columns
    broad = _gaussian(folds, -0.2, 2.6 + 0.24 * activity.kp)
    longitude_envelope = (0.58 + 0.28 * np.sin(4 * phase + time / 1240) ** 2) * (
        1 - 0.78 * daylight
    )

    green = _gaussian(height, 114, 18) * (
        0.92 * curtain + (0.15 + 0.17 * storm) * broad
    )
    red_band = _gaussian(magnetic_lat, red_edge + 2.4 + 0.6 * fold, 1.1 + 1.75 * storm)
    red = _gaussian(height, 239, 63) * (
        (0.14 + 0.32 * storm) * curtain + 0.028 * broad + 0.28 * storm * red_band
    )
    violet = _gaussian(height, 98, 10) * (0.04 + 0.08 * storm) * curtain
    violet += _gaussian(height, 257, 55) * 0.075 * storm * (red_band + 0.5 * curtain)
    return longitude_envelope[:, None] * (
        green[:, None] * _GREEN + red[:, None] * _RED + violet[:, None] * _VIOLET
    )


def auroral_radiance(latitude, longitude, eye_m, rays, sun, time, activity):
    """Integrate emission on dipole field lines for a batch of local ENU rays."""
    depression = -np.rad2deg(np.arcsin(sun[2]))
    darkness = _smoothstep((depression - 4) / 14)
    radiance = np.zeros((len(rays), 3), dtype=np.float64)
    if darkness <= 0:
        return radiance

    enu = axes(latitude, longitude)
    origin = _unit(ecef(latitude, longitude, 0)) * (_EARTH_KM + max(eye_m, 0) / 1000)
    length2 = origin @ origin
    earth_rays = rays @ enu
    radial = earth_rays @ origin
    above = (radial >= 0) | (radial**2 < length2 - _EARTH_KM**2)
    earth_rays, radial = earth_rays[above], radial[above]
    if not len(radial):
        return radiance

    north = dipole_north(time)
    meridian = _unit(np.array([1.0, 0.0, 0.0]) - north[0] * north)
    east = np.cross(north, meridian)
    earth_sun = sun @ enu
    equatorial_sun = _unit(earth_sun - (earth_sun @ north) * north)
    solar_longitude = np.arctan2(equatorial_sun @ east, equatorial_sun @ meridian)
    instant = (
        time.timestamp() - 946_728_000
    )  # J2000 UTC reference for procedural motion.
    rgb = np.zeros((len(radial), 3))
    step = 5.0
    for height in np.arange(85 + step / 2, 435, step):
        radius = _EARTH_KM + height
        chord = np.sqrt(np.maximum(0.0, radial**2 + radius**2 - length2))
        along = chord - radial
        location = (origin + along[:, None] * earth_rays) / radius
        sine = location @ north
        latitude_at_110 = np.rad2deg(
            np.arccos(
                np.sqrt(
                    np.clip(
                        (1 - sine**2) * (_EARTH_KM + _REFERENCE_HEIGHT_KM) / radius,
                        0,
                        1,
                    )
                )
            )
        )
        longitude_at_110 = np.arctan2(location @ east, location @ meridian)
        daylight = 0.5 + 0.5 * np.cos(longitude_at_110 - solar_longitude)
        emission = _emission(
            height,
            latitude_at_110,
            longitude_at_110 + 0.11 * np.sign(sine),
            daylight,
            activity,
            instant,
        )
        rgb += (step * radius / chord)[:, None] * emission

    # AE affects the envelope. It does not locate observed individual curtains.
    scale = (
        0.0011
        * (0.035 + (activity.kp / 7) ** 1.7)
        * (1 + 0.30 * np.sqrt(activity.ae_nt / 500))
    )
    radiance[above] = rgb * scale * darkness
    return radiance


def visible_aurora(world, environment=None):
    if world.geomagnetic_activity is None or world.sun[2] >= np.sin(np.deg2rad(-4)):
        return None
    cloud = environment.cloud_transmission if environment is not None else None
    if world.clouds and cloud is None:
        return None

    right, up = camera_axes(world.look)
    width, height = _SIZE
    x, y = np.meshgrid(
        (np.arange(width) + 0.5) * (1280 / width) - 640,
        (np.arange(height) + 0.5) * (720 / height) - 360,
    )
    rays = _unit(
        world.look
        + (x.ravel()[:, None] * right + y.ravel()[:, None] * up) / world.focal
    )
    eye_m = world.eye[2] + world.source.datum
    light = auroral_radiance(
        world.source.lat,
        world.source.lon,
        eye_m,
        rays,
        world.sun,
        world.utc,
        world.geomagnetic_activity,
    )
    light *= directional_air_transmission(eye_m, rays[:, 2], world.aerosol_extinction)
    if cloud is not None:
        light *= sample_radiance(cloud, rays)
    if light.max() < 1e-5:
        return None
    return CameraSkyImage(
        light.reshape(height, width, 3).astype(np.float32),
        world.look,
        right * world.focal / 1280,
        up * world.focal / 720,
    )
