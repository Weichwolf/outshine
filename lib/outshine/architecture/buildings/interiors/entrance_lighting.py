from dataclasses import dataclass
from math import floor

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.mesh_members import rectangular_member
from outshine.materials.palette import ENTRANCE_LIGHT_LENS

ENTRANCE_LIGHT_CD = 480.0
ENTRANCE_LIGHT_BEAM_DEG = 112.0
ENTRANCE_LIGHT_REACH_M = 5.5
FIXTURE_LENGTH_M = 0.46
FIXTURE_WIDTH_M = 0.21
FIXTURE_DEPTH_M = 0.045


@dataclass(frozen=True, slots=True)
class EntranceLightSeat:
    ceiling_seat: tuple[float, float, float]
    along_wall: tuple[float, float]


def passage_light_seats(passage, cut):
    """Space downward lights along continuous covered spans beyond daylight reach."""
    if passage.floor_lighting:
        return
    height = passage.crown_m - passage.floor_m
    spans = (
        (
            segment
            for path in passage.ground_branches
            for segment in shapely.get_segments(path)
        )
        if passage.ground_branches
        else shapely.get_parts(passage.route.intersection(cut))
    )
    # At a junction a bend can hide both daylight openings. Use the
    # reach of the fixtures on each straight run behind the bend.
    minimum = ENTRANCE_LIGHT_REACH_M / 2 if passage.ground_branches else 2 * height
    spacing = ENTRANCE_LIGHT_REACH_M if passage.ground_branches else 1.5 * height
    for span in spans:
        if span.geom_type != "LineString" or height <= 0 or span.length <= minimum:
            continue
        count = max(1, floor(span.length / spacing))
        for station in np.linspace(0, span.length, count + 2)[1:-1]:
            # Use the local tangent even when a winding aisle returns to its start.
            ends = shapely.get_coordinates(
                shapely.line_interpolate_point(
                    span, station + np.array([-0.5, 0.5]) * FIXTURE_LENGTH_M
                )
            )
            tangent = ends[1] - ends[0]
            length = np.linalg.norm(tangent)
            if length < 1e-6:
                continue
            axis = tangent / length
            half = axis * (FIXTURE_LENGTH_M / 2)
            side = axis[::-1] * [-1, 1] * (FIXTURE_WIDTH_M / 2)
            corners = np.array([-half - side, half - side, half + side, -half + side])
            xy = np.asarray(span.interpolate(station).coords[0])
            if cut.covers(shapely.Polygon(corners + xy)):
                yield EntranceLightSeat((*xy, passage.crown_m), tuple(axis))


def concourse_light_seats(floor):
    """Cover the varying hall width with rows parallel to the public walk."""
    yield from _rows(floor, floor.main, list(floor.axis.coords)[1:])
    if floor.link:
        yield from _rows(floor, floor.link.corridor, floor.link.route.coords)


def _rows(floor, footprint, axis):
    height = floor.ceiling - floor.elevation
    if not 0 < height < ENTRANCE_LIGHT_REACH_M:
        return
    # Each cell corner must lie inside the beam and the light's reach.
    reach = np.sqrt(ENTRANCE_LIGHT_REACH_M**2 - height**2)
    radius = min(reach, height * np.tan(np.deg2rad(ENTRANCE_LIGHT_BEAM_DEG / 2)))
    pitch = np.sqrt(2) * radius
    if pitch < FIXTURE_LENGTH_M:
        return
    xy = np.asarray(axis)
    along = xy[-1] - xy[0]
    along /= np.linalg.norm(along)
    across = along[::-1] * [-1, 1]
    corners = shapely.get_coordinates(footprint)
    low, high = (corners @ along).min(), (corners @ along).max()
    limits = corners @ across
    ends = np.outer([limits.min() - 1, limits.max() + 1], across)
    rows = int(np.ceil((high - low) / pitch))
    available = footprint.buffer(-np.hypot(FIXTURE_LENGTH_M, FIXTURE_WIDTH_M) / 2)
    for i in range(rows):
        centre = along * (low + (i + 0.5) * (high - low) / rows)
        cut = footprint.intersection(shapely.LineString(centre + ends))
        for section in shapely.get_parts(cut):
            columns = int(np.ceil(section.length / pitch))
            for j in range(columns):
                point = section.interpolate((j + 0.5) / columns, normalized=True)
                if available.covers(point):
                    yield EntranceLightSeat(
                        (point.x, point.y, floor.ceiling), tuple(along)
                    )


def install_entrance_luminaires(meshes, seats, clearances):
    positions = []
    for mounting in seats:
        seat = np.asarray(mounting.ceiling_seat)
        axis = np.r_[mounting.along_wall, 0.0]
        cross = np.array([-axis[1], axis[0], 0.0])
        centre = seat - [0.0, 0.0, FIXTURE_DEPTH_M / 2]
        half = axis * (FIXTURE_LENGTH_M / 2)
        fixture = MeshBuffers()
        rectangular_member(
            fixture,
            centre - half,
            centre + half,
            cross,
            FIXTURE_WIDTH_M,
            FIXTURE_DEPTH_M,
            "frame",
        )
        face = seat - [0.0, 0.0, FIXTURE_DEPTH_M + 0.002]
        lens_u = axis * (FIXTURE_LENGTH_M / 2 - 0.025)
        lens_v = cross * (FIXTURE_WIDTH_M / 2 - 0.018)
        pane = np.array(
            [
                face - lens_u - lens_v,
                face - lens_u + lens_v,
                face + lens_u + lens_v,
                face + lens_u - lens_v,
            ]
        )
        fixture.add(ENTRANCE_LIGHT_LENS, pane, [(0, 1, 2), (0, 2, 3)])
        if any(
            cut.intersects_surface(np.asarray(vertices), np.asarray(faces))
            for cut in clearances
            for vertices, faces in fixture.values()
        ):
            continue
        for material, (vertices, faces) in fixture.items():
            meshes.add(material, vertices, faces)
        positions.append(tuple(face - [0.0, 0.0, 0.016]))
    return tuple(positions)
