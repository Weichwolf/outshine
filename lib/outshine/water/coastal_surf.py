"""Depth-limited wave slopes and aerated wash on fitted coastal water."""

from dataclasses import dataclass
from datetime import datetime
from math import tau

import numpy as np
import shapely

from outshine.geometry.geodesy import metres_at
from outshine.vegetation.plant_sites import patch_density

from .shore_grade import coast_feet, segment_index, smoothstep
from .water_bed import blend_surveyed_depth, natural_depth
from .waves import GRAVITY

SURF_TEXEL_M = 0.55
SURF_REACH_M = 46.0
BREAKER_INDEX = 0.78
FOAM_UNDERSIDE = (0.42, 0.47, 0.45)
WAVE_COMPONENTS = ((-27, 1.18, 0.42, 1.8), (0, 1.0, 1.0, 0.4), (28, 0.91, 0.54, 4.9))
COMPONENT_POWER = sum(gain**2 for _, _, gain, _ in WAVE_COMPONENTS)


@dataclass(frozen=True, slots=True)
class CoastalWaveState:
    source_id: str
    station_lon_lat: tuple[float, float]
    significant_height_m: float
    peak_period_s: float
    from_deg: float
    phase_utc: datetime

    @classmethod
    def from_recipe(cls, recipe):
        wave = cls(
            str(recipe["source_id"]),
            tuple(map(float, recipe["station_lon_lat"])),
            float(recipe["significant_height_m"]),
            float(recipe["peak_period_s"]),
            float(recipe["from_deg"]),
            datetime.fromisoformat(recipe["phase_utc"]),
        )
        lon, lat = wave.station_lon_lat
        if not (
            wave.source_id and -180 <= lon <= 180 and -89 < lat < 89
            and 0 <= wave.significant_height_m <= 15 and 2 <= wave.peak_period_s <= 32
            and 0 <= wave.from_deg < 360 and wave.phase_utc.utcoffset() is not None
        ):
            raise ValueError("expected a keyed ocean wave state with a geographic station and UTC phase")
        return wave


@dataclass(frozen=True, slots=True)
class CoastalSurf:
    pixels: np.ndarray
    transform: tuple


def ramp(value, start, end):
    return smoothstep(np.clip((value - start) / (end - start), 0, 1))


def ray_exposure(footprint, xy, direction, scale):
    """Sample a short up-wave aperture, including occlusion by islands."""
    reach = SURF_REACH_M * 2
    vectors = np.stack((xy, xy - reach * direction / scale), axis=1)
    rays = shapely.linestrings(vectors)
    # Test only through the local aperture. The offshore forcing already
    # represents the incident sea state at a larger scale.
    return shapely.covers(footprint, rays)


def wave_fields(source, body, xy, into_bank, distance, depth, state, utc, seed):
    lon, lat = state.station_lon_lat
    metres = metres_at(lat)
    scale = metres / source.metres
    offset = (np.array([source.lon, source.lat]) - (lon, lat))
    offset[0] = (offset[0] + 180) % 360 - 180
    metric = xy * scale + offset * metres
    age = (utc - state.phase_utc).total_seconds()
    group = patch_density(source, xy, seed ^ 0x903A, scale=3.1)
    windward = np.zeros(len(xy))
    wave_height = np.zeros(len(xy))
    trailing_height = np.zeros(len(xy))
    slope = np.zeros_like(xy)
    # Dispersion gives the incident spacing. The shoreward component
    # contracts over the last few wavelengths as celerity falls in shallow water.
    for shift, frequency, gain, phase_bias in WAVE_COMPONENTS:
        theta = np.deg2rad(state.from_deg + 180 + shift)
        direction = np.array((np.sin(theta), np.cos(theta)))
        open_wave = ray_exposure(body.footprint, xy, direction, scale)
        incidence = np.clip(into_bank @ direction, 0, 1)
        shade = 0.24 + 0.76 * open_wave
        windward += gain**2 * shade**2 * (0.22 + 0.78 * incidence)
        omega = tau * frequency / state.peak_period_s
        offshore_k = omega**2 / GRAVITY
        shallow_k = omega / np.sqrt(GRAVITY * np.maximum(depth, 0.65))
        compression = 0.65 * np.maximum(shallow_k - offshore_k, 0) * incidence
        phase = (metric @ direction) * offshore_k - distance * compression - omega * age
        phase += phase_bias + 1.8 * (group - 0.5)
        # Hs = 4 sigma for the incident train. The sum of squared component
        # amplitudes is scaled so its variance matches that sea state.
        amplitude = gain * state.significant_height_m / np.sqrt(8 * COMPONENT_POWER)
        wave_height += amplitude * shade * np.sin(phase)
        trailing_height += amplitude * shade * np.sin(phase + 1.05 * frequency)
        slope += (
            (amplitude * shade * np.cos(phase))[:, None]
            * (offshore_k * direction + compression[:, None] * into_bank) * scale
        )

    local_height = state.significant_height_m * np.sqrt(windward / COMPONENT_POWER)
    limited = BREAKER_INDEX * np.maximum(depth, 0.15)
    breaking = ramp(local_height / limited, 0.39, 1.22)
    cover_height = np.maximum(local_height, 0.1)
    crest = ramp(wave_height / cover_height, 0.03, 0.36)
    trailing = ramp(trailing_height / cover_height, -0.04, 0.34)
    drift_theta = np.deg2rad(state.from_deg + 180)
    drift = 0.38 * np.array((np.sin(drift_theta), np.cos(drift_theta))) / scale
    wash_xy = xy - age * drift
    cells = patch_density(source, wash_xy, seed ^ 0x278B, scale=0.26)
    filaments = patch_density(source, wash_xy, seed ^ 0x627F, scale=0.77)
    lace = ramp(0.52 * cells + 0.48 * filaments, 0.34, 0.67)
    persistent = 0.38 * (1 - ramp(distance, 1.5, 12.0))
    impact = ramp(local_height, 0.15, 1.0)
    active = 0.91 * crest
    residual = (persistent + 0.50 * trailing * (1 - persistent)) * (0.10 + 0.90 * lace)
    foam = breaking * impact * (active * (0.47 + 0.53 * lace) + (1 - active) * residual)
    loss = np.minimum(1, limited / np.maximum(local_height, 0.1))
    slope *= loss[:, None]
    return np.column_stack((foam, slope))


def bank_direction(index, xy, scale):
    # The distance gradient blends both coasts at a nearest-segment tie.
    # A single nearest foot flips the incidence at those seams.
    offsets = np.vstack((np.diag(0.5 / scale), -np.diag(0.5 / scale)))
    points = shapely.points((xy[:, None] + offsets).reshape(-1, 2))
    _, distances = index.query_nearest(points, all_matches=False, return_distance=True)
    sides = distances.reshape(-1, 4)
    gradient = sides[:, 2:] - sides[:, :2]
    return gradient / np.maximum(np.linalg.norm(gradient, axis=1, keepdims=True), 0.001)


def coastal_surf(source, shore, extent, state, utc, *, sediment=None, survey=None, seed=0):
    if state is None or state.significant_height_m == 0:
        return None
    selected = next((
        (body, bank) for body, bank in zip(shore.bodies, shore.contacts, strict=True)
        if body.water_class == "ocean" and body.source_id == state.source_id
    ), None)
    if selected is None:
        return None
    body, bank = selected
    strip = bank.buffer(SURF_REACH_M, quad_segs=3).intersection(extent).intersection(body.footprint)
    if strip.is_empty:
        return None
    lon, lat = state.station_lon_lat
    scale = metres_at(lat) / source.metres
    origin = (np.array([source.lon, source.lat]) - [lon, lat])
    origin[0] = (origin[0] + 180) % 360 - 180
    origin *= metres_at(lat)
    lo, hi = np.round(np.asarray(strip.bounds).reshape(2, 2) * scale + origin, 6)
    first = np.floor(lo / SURF_TEXEL_M).astype(int) - 1
    stop = np.ceil(hi / SURF_TEXEL_M).astype(int) + 1
    step = SURF_TEXEL_M / scale
    lower = (first * SURF_TEXEL_M - origin) / scale
    x, y = [a + (np.arange(n) + 0.5) * s for a, n, s in zip(lower, stop - first, step, strict=True)]
    xx, yy = np.meshgrid(x, y)
    inside = shapely.contains_xy(strip, xx, yy)
    xy = np.column_stack((xx[inside], yy[inside]))
    points = shapely.points(xy)
    index, _ = segment_index((bank,))
    (rows, segments), distance = index.query_nearest(
        points, max_distance=SURF_REACH_M, all_matches=False, return_distance=True,
    )
    if not len(rows):
        return None
    xy, points = xy[rows], points[rows]
    feet = coast_feet(index.geometries[segments], points)
    foot = shapely.get_coordinates(feet)
    relief = sediment if sediment is not None and sediment.applies(body, None) else None
    depth = natural_depth(source, body, xy, distance, None, relief, seed)
    if survey is not None and survey.key == ("ocean", state.source_id):
        depth, _ = blend_surveyed_depth(source, survey.bottom, xy, distance, depth)
    into_bank = bank_direction(index, xy, scale)
    values = wave_fields(source, body, xy, into_bank, distance, depth, state, utc, seed)
    edge = shapely.distance(points, extent.boundary)
    gain = (1 - ramp(distance, 0.68 * SURF_REACH_M, SURF_REACH_M)) * ramp(edge, 0, 7.0)
    gain *= shore.protection.weight(feet, foot, np.maximum(distance, 2.5))
    pixels = np.zeros((len(y), len(x), 3), dtype="f4")
    pixels.reshape(-1, 3)[np.flatnonzero(inside)[rows]] = values * gain[:, None]
    return CoastalSurf(pixels, (*lower, *(1 / ((stop - first) * step))))
