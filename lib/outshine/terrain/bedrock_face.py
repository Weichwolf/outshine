"""Recesses and residual shoulders on inferred exposed rock faces."""

import numpy as np

from outshine.geometry.geodesy import ecef
from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.rock_fracture import bed_recess
from outshine.vegetation.plant_sites import earth_pattern
from outshine.water.shore_grade import smoothstep

EXPOSURE_CELLS_PER_DEGREE = 4096
ROCK_FACE_CONTACT_M = 20.0
MAX_ROCK_RECESS_M = 2.8


def rock_face_exposure(source, bounds, substrate):
    """Interpolate the shared bedrock fraction on a geographic lattice."""
    origin = np.array([source.lon, source.lat])
    limits = origin + np.asarray(bounds).reshape(2, 2) / source.metres
    low = np.floor(limits[0] * EXPOSURE_CELLS_PER_DEGREE).astype(int)
    high = np.ceil(limits[1] * EXPOSURE_CELLS_PER_DEGREE).astype(int)
    longitude, latitude = (
        np.arange(a, b + 1) / EXPOSURE_CELLS_PER_DEGREE for a, b in zip(low, high, strict=True)
    )
    lon, lat = np.meshgrid(longitude, latitude)
    rock = substrate.sample(lat.ravel(), lon.ravel())[:, 0].reshape(lat.shape)
    weight = smoothstep(np.clip((rock - 0.48) / 0.39, 0, 1))
    if weight.any():
        corner = (low / EXPOSURE_CELLS_PER_DEGREE - origin) * source.metres
        return TerrainExposure(weight, corner, source.metres / EXPOSURE_CELLS_PER_DEGREE)
    return None


def rock_face_recess(source, xy, elevation, exposure):
    """Resolve discontinuous face recesses below the coarse DEM surface."""
    weights = exposure.sample(xy)
    active = (weights > 0) & np.isfinite(elevation)
    result = np.zeros(len(xy))
    if not active.any():
        return result
    lon, lat = (xy[active] / source.metres + [source.lon, source.lat]).T
    earth = ecef(lat, (lon + 180) % 360 - 180, 0)
    structure = earth_pattern(earth, 0x7359, 71.0)
    weather = earth_pattern(earth, 0x835B, 26.0)
    altitude = elevation[active] + source.datum
    section = altitude + 19.0 * (structure - 0.5) + 8.0 * (weather - 0.5)
    wear = 0.32 + 0.72 * (0.43 * structure + 0.57 * weather)
    recess = bed_recess(section, wear, 33.0, 0.34, 0xE9D3)
    throat = 1 - smoothstep(np.clip(abs(weather - 0.37) / 0.17, 0, 1))
    hollow = smoothstep(np.clip((structure - 0.34) / 0.45, 0, 1))
    recess -= 0.85 * throat * hollow
    detail = getattr(source, "terrain_detail", None)
    if callable(getattr(detail, "coverage", None)):
        weights[active] *= 1 - source.raster_coverage(xy[active])
    result[active] = weights[active] * np.maximum(recess, -MAX_ROCK_RECESS_M)
    return result
