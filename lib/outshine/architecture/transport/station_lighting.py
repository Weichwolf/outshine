from dataclasses import dataclass
from functools import partial
from math import atan2, degrees

import numpy as np
import shapely

from outshine.geometry.mesh_members import rectangular_member
from outshine.materials.palette import TUNNEL_LIGHT_LENS
from outshine.terrain.ground_surface import indexed_surface_elevations

from .bus_platforms import PEDESTRIAN_HEADROOM_M
from .tunnel_lighting import (
    LUMINAIRE_BEAM_DEG,
    LUMINAIRE_DEPTH_M,
    LUMINAIRE_REACH_M,
    LUMINAIRE_WIDTH_M,
    PEDESTRIAN_LUMINAIRE_CD,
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
POST_LIGHT_INTENSITY_CD = 90.0
PASSAGE_POST_SPACING_M = 0.95
POST_LIGHT_LEVEL_M = 0.85
POST_LIGHT_WIDTH_M = 0.065
POST_LIGHT_DEPTH_M = 0.04
POST_LIGHT_INSET_M = 0.035
POST_LIGHT_EDGE_M = 0.080


@dataclass(frozen=True, slots=True)
class StairPostLuminaire:
    mount: tuple[float, float, float]
    inward: tuple[float, float, float]

    @property
    def position(self):
        middle = (POST_LIGHT_INSET_M + POST_LIGHT_EDGE_M) / 2
        return tuple(
            np.asarray(self.mount) + middle * np.asarray(self.inward) - [0, 0, 0.028]
        )


@dataclass(frozen=True, slots=True)
class StationLuminaire:
    fixture: TunnelLuminaire | StairPostLuminaire
    intensity_cd: float
    heading_deg: float = 0.0
    pitch_deg: float = -90.0
    beam_deg: float = LUMINAIRE_BEAM_DEG
    reach_m: float = LUMINAIRE_REACH_M
    radius_m: float = 0.045


def _ceiling_light(fixture, elevation):
    """Rate each emitter for the direct contribution below its lens."""
    lift = fixture.position[2] - elevation
    if not np.isfinite(lift) or lift <= 0:
        # A clipped floor can leave a fitted fixture without a sample.
        return StationLuminaire(fixture, PEDESTRIAN_LUMINAIRE_CD)
    return StationLuminaire(
        fixture, min(DIRECT_TARGET_LUX * lift**2, MAXIMUM_INTENSITY_CD)
    )


def passage_luminaires(underpass, passages, galleries):
    """Use the selected passage floor, including treads and sloping exits."""
    if underpass is not None:
        for fixture in underpass.luminaires:
            yield _ceiling_light(fixture, underpass.floor)
        yield from underpass.stair_lights
    for passage in passages:
        fixtures = passage.luminaires
        if not fixtures:
            continue
        positions = np.asarray([fixture.position for fixture in fixtures])
        sample = indexed_surface_elevations((passage.floor, passage.faces))
        levels = sample(positions[:, :2], ceiling=positions[:, 2])
        for fixture, level in zip(fixtures, levels, strict=True):
            yield _ceiling_light(fixture, level)
    for gallery in galleries:
        for fixture in gallery.luminaires:
            yield _ceiling_light(fixture, gallery.floor)
        yield from gallery.stair_lights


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
        yield _ceiling_light(fixture, floor(centre[None, :2])[0])


def passage_stair_lights(post_seats):
    """Overlap low beams across tread and riser faces of an open shaft."""
    return _post_lights(post_seats, intensity=55.0, pitch=-43.0, beam=124.0)


def _post_lights(post_seats, *, intensity, pitch, beam, undersides=None):
    if not post_seats:
        return ()
    positions, directions = np.asarray(post_seats).transpose(1, 0, 2)
    directions /= np.linalg.norm(directions, axis=1, keepdims=True)
    if undersides is not None:
        walking = positions + 0.75 * directions
        ceiling = -undersides(walking[:, :2], ceiling=-(positions[:, 2] + 0.01))
        keep = ceiling - positions[:, 2] > MAXIMUM_MOUNTING_HEIGHT_M
        positions, directions = positions[keep], directions[keep]

    return tuple(
        StationLuminaire(
            StairPostLuminaire(
                tuple(start + [0, 0, POST_LIGHT_LEVEL_M]), tuple(inward)
            ),
            intensity,
            heading_deg=degrees(atan2(inward[0], inward[1])),
            pitch_deg=pitch,
            beam_deg=beam,
            reach_m=3.2,
            radius_m=0.018,
        )
        for start, inward in zip(positions, directions, strict=True)
    )


def station_luminaires(concourses, structure, post_seats=()):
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
    posts = _post_lights(
        post_seats,
        intensity=POST_LIGHT_INTENSITY_CD,
        pitch=-55.0,
        beam=100.0,
        undersides=undersides,
    )
    return (*lights, *posts)


def draw_station_luminaires(meshes, lights):
    draw_tunnel_luminaires(
        meshes,
        (
            light.fixture
            for light in lights
            if isinstance(light.fixture, TunnelLuminaire)
        ),
    )
    for light in lights:
        if not isinstance(fixture := light.fixture, StairPostLuminaire):
            continue
        mount, inward = np.asarray(fixture.mount), np.asarray(fixture.inward)
        transverse = np.array([-inward[1], inward[0], 0])
        a, b = mount + np.outer([POST_LIGHT_INSET_M, POST_LIGHT_EDGE_M], inward)
        rectangular_member(
            meshes,
            a,
            b,
            transverse,
            POST_LIGHT_WIDTH_M,
            POST_LIGHT_DEPTH_M,
            "painted bridge steel",
        )
        ends = np.stack((a + 0.009 * inward, b - 0.005 * inward)) - [0, 0, 0.021]
        side = 0.023 * transverse
        lens = np.array(
            (ends[0] - side, ends[0] + side, ends[1] + side, ends[1] - side)
        )
        meshes.add(TUNNEL_LIGHT_LENS, lens, [(0, 1, 2), (0, 2, 3)])
