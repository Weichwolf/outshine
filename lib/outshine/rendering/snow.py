"""Shared snow appearance and advected camera-visible flakes."""

from functools import lru_cache
from math import expm1

import numpy as np

from outshine.materials.detail_coordinates import METRES_PER_DEGREE
from outshine.terrain.bank_cover import GRASS_BANK
from outshine.terrain.forest_roadside import FOREST_ROADSIDE
from outshine.terrain.granodiorite import ROCK_MATERIAL
from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.terrain.mapped_scree import SCREE_BLENDS, SCREE_CLAST
from outshine.terrain.moraine import MORAINE_BLENDS, MORAINE_CLAST, MORAINE_GRAVEL
from outshine.terrain.native_tracks import DRY_ROAD_MATERIALS
from outshine.terrain.open_trails import TRAIL_BLEND_TARGETS
from outshine.terrain.stone_cover import STONE_BLEND_BASES
from outshine.terrain.trail_stones import VERGE_STONE
from outshine.vegetation.bryophytes import BOREAL_MOSS_FLOOR, MOSS_MAT
from outshine.weather.visibility import SNOW_DIAMETER_M, SNOW_FALL_SPEED_M_S

from .water_reflection import camera_axes

SNOW_COLOUR = (0.81, 0.85, 0.89)
SNOW_ROUGHNESS = 0.88
SNOW_SLOPE = (0.48, 0.82)
_TERRAIN = frozenset(
    (
        *SOIL_MATERIALS,
        FOREST_ROADSIDE,
        GRASS_BANK,
        "regional soil",
        "distant terrain",
        "unpaved path",
        *TRAIL_BLEND_TARGETS,
        "scree",
        SCREE_CLAST,
        *SCREE_BLENDS,
        MORAINE_CLAST,
        MORAINE_GRAVEL,
        *MORAINE_BLENDS,
        *DRY_ROAD_MATERIALS.values(),
        ROCK_MATERIAL,
        VERGE_STONE,
        MOSS_MAT,
        BOREAL_MOSS_FLOOR,
    )
)

_TILE_M = 24.0
_EAST_FACTOR = (
    round(360 * METRES_PER_DEGREE[0] / _TILE_M) * _TILE_M / (360 * METRES_PER_DEGREE[0])
)
_RANGE_M = 8.0


def ground_snow(name, depth_m):
    name = STONE_BLEND_BASES.get(name, name)
    return -expm1(-depth_m / 0.035) if name in _TERRAIN else 0.0


@lru_cache(maxsize=4)
def _particle_samples(seed):
    rng = np.random.default_rng(seed)
    return rng.random((32768, 7))


def _particle_offsets(samples, frame, eye, wind_displacement_m, seconds):
    scale = frame.scale * (_EAST_FACTOR, 1.0, 1.0)
    eye_phase = frame.origin * (_EAST_FACTOR, 1.0, 1.0) + scale * eye
    drift = np.array([*wind_displacement_m, 0.0]) * scale
    shift = samples[:, :3] * _TILE_M + drift - eye_phase
    speed = SNOW_FALL_SPEED_M_S * (0.7 + 0.6 * samples[:, 4])
    shift[:, 2] -= np.remainder(speed * seconds, _TILE_M)
    offsets = (np.remainder(shift + _TILE_M / 2, _TILE_M) - _TILE_M / 2) / scale
    east_period = _TILE_M / scale[0]
    repeats = int(np.ceil(max(0.0, _RANGE_M / east_period - 0.5)))
    copies = np.arange(-repeats, repeats + 1, dtype=float) * east_period
    return offsets, copies


def visible_snow(world, seed):
    """Return irregular physical-size flake quads for an above-water camera."""
    weather = world.weather_state
    if world.submerged is not None or weather is None or weather.snowfall_cm_h <= 0:
        return None
    samples = _particle_samples(seed)
    fraction = weather.snowfall_cm_h / (weather.snowfall_cm_h + 1.3)
    # The geographic frame compresses the east dimension at high latitude.
    size_weight = np.clip(
        (fraction - samples[:, 3] * world.detail_frame.scale[0]) / 0.06, 0, 1
    )
    active = size_weight > 0
    samples, size_weight = samples[active], size_weight[active]
    offsets, copies = _particle_offsets(
        samples,
        world.detail_frame,
        world.eye,
        (1000 * weather.drift_east_km, 1000 * weather.drift_north_km),
        world.utc.timestamp(),
    )
    positions = offsets[None, :, :] + copies[:, None, None] * np.array([1, 0, 0])
    distances = np.linalg.norm(positions, axis=-1)
    forward = positions @ world.look
    altitude = (positions[..., 2] + world.eye[2] + world.frame.datum) * 0.001
    layer = world.visibility_layers[-1]
    layer_fraction = (altitude - layer.bottom_km) / (layer.top_km - layer.bottom_km)
    area = (
        np.clip((_RANGE_M - distances) / 1.0, 0, 1)
        * np.clip((forward - 0.16) / 0.18, 0, 1)
        * np.clip(layer_fraction / 0.18, 0, 1)
        * np.clip((1 - layer_fraction) / 0.42, 0, 1)
    )
    visible = area > 0
    if not visible.any():
        return None
    _, index = np.nonzero(visible)
    selected = samples[index]
    centre = positions[visible] + world.eye
    radius = (
        SNOW_DIAMETER_M
        * (0.3 + 1.1 * selected[:, 4] ** 2)
        * size_weight[index]
        * area[visible]
    )
    angle = 2 * np.pi * selected[:, 5]
    right, up = camera_axes(world.look)
    axis_a = (np.cos(angle)[:, None] * right + np.sin(angle)[:, None] * up) * radius[
        :, None
    ]
    axis_b = (-np.sin(angle)[:, None] * right + np.cos(angle)[:, None] * up) * radius[
        :, None
    ]
    skew = (0.54 + 0.4 * selected[:, 6])[:, None]
    vertices = np.stack(
        (
            centre - axis_a,
            centre - axis_b * skew,
            centre + axis_a * skew,
            centre + axis_b,
        ),
        axis=1,
    )
    faces = np.arange(vertices.shape[0] * 4, dtype=np.int32).reshape(-1, 4)
    return vertices.reshape(-1, 3), faces


def snow_radiance(sky):
    # Diffuse radiance of a small, bright particle illuminated from above.
    return tuple(np.asarray(sky) * np.asarray(SNOW_COLOUR) * 0.8)
