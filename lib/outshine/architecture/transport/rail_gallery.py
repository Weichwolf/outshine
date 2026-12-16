"""Fit and draw a covered rail passage carried by a building plinth."""

from dataclasses import replace

import numpy as np
import shapely
from scipy.interpolate import CubicHermiteSpline

from outshine.contracts import Mesh
from outshine.geometry.route_sections import (
    profile_triangles,
    profile_vertices,
    route_sections,
)

from .bridges import GUARD_INSET_M, GUARD_POST_HALF_WIDTH_M
from .rail_parameters import (
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
    RAIL_BORE_CLEARANCE_M,
    RAIL_BORE_WIDTH_M,
)
from .rail_tunnels import (
    AREA_TOLERANCE_M2,
    RailTunnel,
    _track_hardware,
    portal_curve,
    tunnel_meshes,
)
from .rail_turnouts import MINIMUM_TURN_RADIUS_M
from .road_tunnels import LINING_DEPTH, TerrainTunnel, wall_panels
from .surface import close_surface

PORTAL_REACH_M = RAIL_BORE_WIDTH_M / 2 + 2 * LINING_DEPTH


def _lead(port, along, reach_limit):
    if port.tangent @ along <= 0:
        return None
    straight = port.track.sleeper_width_m
    turn = np.linalg.norm(port.tangent - along)
    reach = 4 * MINIMUM_TURN_RADIUS_M * turn + 2 * straight
    start = port.point + straight * port.tangent
    for run in reach * np.array([1.0, 1.25, 1.5, 1.75, 2.0]):
        if run > reach_limit:
            break
        stop = port.point + run * along
        if (curve := portal_curve(start, stop, port.tangent, along, along)) is not None:
            return np.vstack((port.point, curve))
    return None


def _gallery_course(axis, first, last):
    span = last.point - first.point
    length = np.linalg.norm(span)
    if length <= 4 * RAIL_BORE_WIDTH_M:
        return None
    chord = shapely.LineString([first.point, last.point])
    if axis.hausdorff_distance(chord) > PORTAL_REACH_M / 4:
        return None
    along = span / length
    left = _lead(first, along, length * 0.45)
    right = _lead(last, -along, length * 0.45)
    if left is None or right is None:
        return None
    course = shapely.LineString(np.vstack((left, right[::-1])))
    return course if course.is_simple else None


def _gallery_floor(course, first, last):
    width = RAIL_BORE_WIDTH_M
    prepared = route_sections(
        course,
        width,
        spread_miters=True,
        width_profile=(
            [0, width, course.length - width, course.length],
            [BALLAST_WIDTH, width, width, BALLAST_WIDTH],
        ),
    )
    if prepared is None:
        return None
    station, sections, _, footprint = prepared
    profile = CubicHermiteSpline(
        [0, station[-1]], [first.elevation, last.elevation], [first.grade, -last.grade]
    )
    if np.max(abs(profile([0, station[-1]], 2))) > MAXIMUM_GRADE_CHANGE:
        return None
    edge = MINIMUM_TURN_RADIUS_M / 2
    crossfall = np.interp(
        station,
        [0, edge, station[-1] - edge, station[-1]],
        [first.crossfall, 0, 0, -last.crossfall],
    )
    xy = profile_vertices(sections)
    offset = np.linalg.norm(sections[:, 1] - sections[:, 0], axis=1)[:, None]
    z = profile(station)[:, None] + crossfall[:, None] * offset * [-0.5, 0, 0.5]
    distance = np.linalg.norm(np.diff(xy, axis=0), axis=2)
    if np.any(abs(np.diff(z, axis=0)) > distance * MAXIMUM_RAIL_GRADE):
        return None
    return TerrainTunnel(
        footprint,
        shapely.Polygon(),
        np.dstack((xy, z)),
        profile_triangles(len(station)),
        (0, len(station) - 1),
        RAIL_BORE_CLEARANCE_M,
    )


def fit_rail_gallery(axis, first, last, foundations, occupied, extent):
    if first.track != last.track:
        return None
    first, last = (
        replace(
            port,
            point=port.point + port.seat_offset_m * port.tangent,
            elevation=port.elevation + port.seat_offset_m * port.grade,
        )
        for port in (first, last)
    )
    course = _gallery_course(axis, first, last)
    if course is None or (floor := _gallery_floor(course, first, last)) is None:
        return None
    section = floor.footprint
    shell = section.buffer(LINING_DEPTH, join_style="mitre")
    if (
        not extent.covers(course)
        or shell.intersection(occupied).area > AREA_TOLERANCE_M2
    ):
        return None
    entrances = shapely.union_all(
        shapely.buffer(shapely.points([first.point, last.point]), PORTAL_REACH_M)
    )
    interior = shell.difference(entrances)
    underside = float(floor.points[:, :, 2].min() - LINING_DEPTH)
    bases = [
        (footprint, top)
        for footprint, top in foundations.items()
        if top <= underside and footprint.covers(interior)
    ]
    if len(bases) != 1:
        return None
    [(base, top)] = bases
    if any(
        footprint != base
        and ceiling > underside
        and footprint.intersection(interior).area > AREA_TOLERANCE_M2
        for footprint, ceiling in foundations.items()
    ):
        return None
    hardware = _track_hardware(floor, first.track)
    if hardware is None:
        return None
    opening_radius = RAIL_BORE_WIDTH_M / 2 + GUARD_INSET_M + GUARD_POST_HALF_WIDTH_M
    portals = tuple(
        (
            port.owner,
            shapely.LineString(
                port.point + PORTAL_REACH_M * np.array([[-1], [1]]) * port.tangent
            ).buffer(
                opening_radius,
                cap_style="flat",
            ),
        )
        for port in (first, last)
        if port.owner is not None
    )
    # A skew building edge can still cross the track beyond the portal plane.
    approaches = []
    for port, edge in ((first, floor.points[0]), (last, floor.points[-1])):
        slope = np.r_[port.tangent, port.grade]
        outer = edge - (PORTAL_REACH_M + opening_radius) * slope
        inner = edge + LINING_DEPTH * slope
        approaches.append(np.vstack((inner, outer))[profile_triangles(2)])
    return RailTunnel(
        floor,
        hardware,
        frozenset(),
        clip_bounds=None if extent.covers(shell) else extent.bounds,
        enclosures=(base,),
        gallery_base_m=top,
        gallery_portals=portals,
        gallery_approaches=tuple(approaches),
        gauge_m=first.track.gauge_m,
    )


def draw_gallery(meshes, gallery):
    meshes = tunnel_meshes(meshes, gallery)
    bore = gallery.bore
    points = bore.points.reshape(-1, 3)
    floor = close_surface(Mesh(points, bore.faces[:, ::-1]), LINING_DEPTH)
    faces = len(bore.faces)
    meshes.add("rail ballast", floor.vertices, floor.triangles[:faces])
    meshes.add("bridge deck", floor.vertices, floor.triangles[faces:])
    edges = bore.points[:, [0, -1]]
    across = edges[:, 1, :2] - edges[:, 0, :2]
    across *= LINING_DEPTH / np.linalg.norm(across, axis=1)[:, None]
    outside = edges.copy()
    outside[:, 0, :2] -= across
    outside[:, 1, :2] += across
    inside_top = edges + [0, 0, bore.clearance]
    outside_top = outside + [0, 0, bore.clearance + LINING_DEPTH]
    roof = close_surface(
        Mesh(outside_top.reshape(-1, 3), profile_triangles(len(edges), 2)[:, ::-1]),
        LINING_DEPTH,
    )
    meshes.add("bridge deck", roof.vertices, roof.triangles)
    for side in (0, 1):
        exterior = outside[:, side].copy()
        exterior[:, 2] = gallery.gallery_base_m
        groups = (
            (exterior, outside_top[:, side], side == 1),
            (edges[:, side], inside_top[:, side], side == 0),
        )
        for low, high, reverse in groups:
            low, high = (
                np.stack((low[:-1], low[1:]), axis=1),
                np.stack((high[:-1], high[1:]), axis=1),
            )
            wall_panels(meshes, low, high, reverse=reverse)
        for end in (0, -1):
            bottom = np.array([exterior[end], edges[end, side]])
            top = np.array([outside_top[end, side], inside_top[end, side]])
            wall_panels(
                meshes, bottom[None], top[None], reverse=(side == 0) == (end == 0)
            )
    for material, vertices, faces in gallery.hardware:
        meshes.add(material, vertices, faces)
