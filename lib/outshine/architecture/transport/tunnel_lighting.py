"""Low-profile operating lights fitted to a covered transit section."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.mesh_members import rectangular_member
from outshine.materials.palette import TUNNEL_LIGHT_LENS
from outshine.terrain.ground_surface import indexed_surface_elevations

MAX_SPACING_M = 7.5
LUMINAIRE_LENGTH_M = 0.48
LUMINAIRE_WIDTH_M = 0.18
LUMINAIRE_DEPTH_M = 0.045
LUMINAIRE_MOUNT_M = 0.02
LENS_DEPTH_M = LUMINAIRE_DEPTH_M + 0.002
LUMINAIRE_CD = 1700.0
LUMINAIRE_REACH_M = 11.0
LUMINAIRE_BEAM_DEG = 124.0
LUMINAIRE_BLEND = 0.32
PEDESTRIAN_LUMINAIRE_CD = 180.0
PEDESTRIAN_LIGHT_SPACING_M = 4.0
STAIR_LIGHT_SETBACK_M = 0.40


@dataclass(frozen=True, slots=True)
class TunnelLuminaire:
    roof_seat: tuple[tuple[float, float, float], tuple[float, float, float]]
    transverse: tuple[float, float, float]
    position: tuple[float, float, float]


def tram_luminaires(bore, single_track):
    return _bore_luminaires(bore, 0.73 if single_track else 0.5, MAX_SPACING_M, 0.0)


def pedestrian_luminaires(bore):
    return _bore_luminaires(bore, 0.5, PEDESTRIAN_LIGHT_SPACING_M, LUMINAIRE_DEPTH_M)


def _bore_luminaires(bore, offset, spacing, recess):
    if not bore.roof:
        return ()
    floor = indexed_surface_elevations(bore.lining_floor())
    luminaires = []
    for first, last in bore.roof:
        if first >= last:
            continue
        rows = bore.points[first : last + 1, :, :2]
        axis = shapely.LineString(rows[:, 0] * (1 - offset) + rows[:, -1] * offset)
        luminaires.extend(
            ceiling_luminaires(
                axis, lambda xy: floor(xy) + bore.clearance + recess, spacing
            )
        )
    return tuple(luminaires)


def ceiling_luminaires(axis, height, spacing=MAX_SPACING_M):
    if axis.length < 2 * LUMINAIRE_LENGTH_M:
        return ()
    count = int(np.ceil(axis.length / spacing))
    stations = (np.arange(count) + 0.5) * axis.length / count
    return _ceiling_fixtures(axis, height, stations)


def stair_approach_luminaires(axis, height):
    """Keep the last lens over the landing, close to the first riser."""
    if axis.length < 2 * LUMINAIRE_LENGTH_M:
        return ()
    # Leave half a pitch at the entry. Fit the remaining whole pitches
    # back from the stair so neither end depends on a rounding remainder.
    run = axis.length - STAIR_LIGHT_SETBACK_M
    count = int(np.ceil(run / PEDESTRIAN_LIGHT_SPACING_M + 0.5))
    stations = (np.arange(count) + 0.5) * (run / (count - 0.5))
    return _ceiling_fixtures(axis, height, stations)


def _ceiling_fixtures(axis, height, stations):
    samples = shapely.get_coordinates(
        shapely.line_interpolate_point(
            axis,
            (stations[:, None] + np.array([-0.5, 0, 0.5]) * LUMINAIRE_LENGTH_M).ravel(),
        )
    ).reshape(-1, 3, 2)
    roof = height(samples.reshape(-1, 2)).reshape(-1, 3)
    fixtures = []
    for points, levels in zip(samples, roof, strict=True):
        if not np.isfinite(levels).all():
            continue
        tangent = points[2] - points[0]
        extent = np.linalg.norm(tangent)
        if extent < 1e-6:
            continue
        cross = tangent[::-1] * [-1, 1] / extent
        supports = np.c_[points[[0, 2]], levels[[0, 2]]]
        lens_height = levels[1] - LUMINAIRE_DEPTH_M - 0.012
        fixtures.append(
            TunnelLuminaire(
                tuple(map(tuple, supports)), (*cross, 0.0), (*points[1], lens_height)
            )
        )
    return tuple(fixtures)


def draw_tunnel_luminaires(meshes, luminaires):
    for light in luminaires:
        seats = np.asarray(light.roof_seat)
        rise = np.array([0, 0, -0.5 * (LUMINAIRE_DEPTH_M - LUMINAIRE_MOUNT_M)])
        rectangular_member(
            meshes,
            *(seats + rise),
            np.asarray(light.transverse),
            LUMINAIRE_WIDTH_M,
            LUMINAIRE_DEPTH_M + LUMINAIRE_MOUNT_M,
            "painted bridge steel",
        )
        ends = seats - [0, 0, LENS_DEPTH_M]
        side = np.asarray(light.transverse) * (LUMINAIRE_WIDTH_M / 2 - 0.02)
        lens = np.asarray(
            (ends[0] - side, ends[0] + side, ends[1] + side, ends[1] - side)
        )
        meshes.add(TUNNEL_LIGHT_LENS, lens, [(0, 1, 2), (0, 2, 3)])
