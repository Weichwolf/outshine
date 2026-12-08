from dataclasses import dataclass
from functools import partial

import numpy as np
import shapely

from outshine.terrain.ground_surface import indexed_surface_elevations

from .bus_platforms import PEDESTRIAN_HEADROOM_M
from .tunnel_lighting import (
    LUMINAIRE_DEPTH_M,
    LUMINAIRE_WIDTH_M,
    TunnelLuminaire,
    ceiling_luminaires,
    draw_tunnel_luminaires,
)

FIXTURE_SPACING_M = 5.0
FIXTURE_SEPARATION_M = 1.6
MAXIMUM_MOUNTING_HEIGHT_M = 8.0
SEATING_TOLERANCE_M = 0.015
DIRECT_TARGET_LUX = 60.0
MAXIMUM_INTENSITY_CD = 3600.0


@dataclass(frozen=True, slots=True)
class StationLuminaire:
    fixture: TunnelLuminaire
    intensity_cd: float


def _stair_elevation(axis, stations, heights, xy):
    at = shapely.line_locate_point(axis, shapely.points(xy))
    tread = np.searchsorted(stations[1:-1], at, side="right")
    return heights[tread]


def _walk_tracks(concourse):
    for aisle in concourse.aisles:
        for axis in shapely.get_parts(aisle.intersection(concourse.footprint)):
            if axis.geom_type == "LineString" and not axis.is_empty:
                yield shapely.normalize(axis), concourse.height
    for stair in concourse.stairs:
        xy = stair.sections.mean(axis=1)
        axis = shapely.LineString(xy)
        stations = np.r_[0, np.linalg.norm(np.diff(xy, axis=0), axis=1).cumsum()]
        yield axis, partial(_stair_elevation, axis, stations, stair.heights)


def _soffit_index(structure):
    edges = structure[:, 1:] - structure[:, :1]
    bottom = (edges[:, 0, 0] * edges[:, 1, 1] - edges[:, 0, 1] * edges[:, 1, 0]) < -1e-8
    xyz = structure[bottom].reshape(-1, 3)
    return indexed_surface_elevations(
        (xyz * [1, 1, -1], np.arange(len(xyz)).reshape(-1, 3))
    )


def _fit_track(axis, floor, undersides):
    def roof(xy):
        z = floor(xy)
        ceiling = -undersides(xy, ceiling=-(z + 0.01))
        lift = ceiling - z
        minimum = PEDESTRIAN_HEADROOM_M + LUMINAIRE_DEPTH_M + SEATING_TOLERANCE_M
        return np.where(
            (lift >= minimum) & (lift <= MAXIMUM_MOUNTING_HEIGHT_M), ceiling, np.nan
        )

    for fixture in ceiling_luminaires(axis, roof, spacing=FIXTURE_SPACING_M):
        supports = np.asarray(fixture.roof_seat)
        centre = np.asarray(fixture.position)
        strip = np.linspace(supports[0], supports[1], 3)
        across = np.asarray(fixture.transverse) * LUMINAIRE_WIDTH_M / 2
        corners = np.r_[strip + across, strip - across]
        if not np.all(abs(roof(corners[:, :2]) - corners[:, 2]) <= SEATING_TOLERANCE_M):
            continue
        height = centre[2] - floor(centre[None, :2])[0]
        yield StationLuminaire(
            fixture, min(DIRECT_TARGET_LUX * height**2, MAXIMUM_INTENSITY_CD)
        )


def station_luminaires(concourses, structure):
    undersides = _soffit_index(structure)
    lights = []
    positions = []
    for concourse in concourses:
        for axis, floor in _walk_tracks(concourse):
            for light in _fit_track(axis, floor, undersides):
                position = light.fixture.position
                if (
                    positions
                    and np.min(np.linalg.norm(np.asarray(positions) - position, axis=1))
                    < FIXTURE_SEPARATION_M
                ):
                    continue
                lights.append(light)
                positions.append(position)
    return tuple(lights)


def draw_station_luminaires(meshes, lights):
    draw_tunnel_luminaires(meshes, (light.fixture for light in lights))
