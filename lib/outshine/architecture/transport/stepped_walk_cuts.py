"""Fit a dry pedestrian cut with short stair flights at its ground approaches."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.route_sections import route_sections
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import face_height, surface_overlay

from .bridge_junctions import patch_mesh
from .bridge_passages import Passage, PassageRoute
from .bridge_walk_sharing import (
    MAXIMUM_DETOUR_M,
    _walk_graph,
    has_dependent_walk,
    walk_section,
)
from .deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from .stairs import Stairway, fit_stairway
from .walk_graph import nearest_walk_junction

GROUND_TREAD_TOLERANCE_M = 0.005
MAXIMUM_FLIGHT_RISERS = 16


@dataclass(frozen=True, slots=True)
class SteppedWalkCut:
    floor: Passage
    stairs: tuple[Stairway, Stairway]
    footprint: shapely.Geometry
    clearance_floors: tuple


def _ground_port(port, ground):
    a, b = port.edge
    fractions = np.r_[0.0, ground.sections.end_breaks(a, b), 1.0]
    return np.all(
        abs(ground.height(a + fractions[:, None] * (b - a)) - port.elevation)
        <= GROUND_TREAD_TOLERANCE_M
    )


def _covered_treads(flight, deck, clearance):
    for tread, z in zip(flight.treads, flight.heights, strict=True):
        under = tread.intersection(deck)
        if under.area > 1e-8:
            xy = shapely.get_coordinates(tread)[:-1]
            yield (
                Mesh(np.c_[xy, np.full(4, z)], np.array([[0, 1, 2], [0, 2, 3]])),
                under,
                clearance,
            )


def fit_stepped_walk_cut(walk, deck, roof, ground, routes, blocked, access, margin):
    if walk.replaceable_source is None:
        return None
    reach = walk.span.buffer(MAXIMUM_DETOUR_M / 2)
    routes = tuple(routes.query(reach)) if hasattr(routes, "query") else routes
    graph = _walk_graph(reach, deck, routes, walk.width)
    ends = tuple(
        nearest_walk_junction(graph, xy)
        for xy in (walk.span.coords[0], walk.span.coords[-1])
    )
    if any(end is None for end in ends):
        return None
    course = walk_section(walk, ends)
    if (
        course is None
        or course.length > MAXIMUM_DETOUR_M
        or access.query(course, "dwithin", distance=walk.width / 12).size
        or has_dependent_walk(course, walk, routes)
    ):
        return None

    first, last = sorted(
        course.project(shapely.Point(p))
        for p in (walk.span.coords[0], walk.span.coords[-1])
    )
    if min(first, course.length - last) < walk.width:
        return None
    middle = substring(course, first, last)
    profile = route_sections(middle, walk.width)
    if profile is None:
        return None
    station, sections, _, area = profile
    if area.intersection(blocked).area > 1e-7:
        return None
    covered = area.intersection(deck)
    seed = patch_mesh(area, ground.height, np.asarray(middle.coords[0]), walk.width / 2)
    xy, panels, _ = surface_overlay(roof, seed, covered)
    if not len(xy):
        return None
    clearance = LOWER_CLEARANCE["path"] + margin
    limit = float(min(face_height(roof, panels, xy))) - SLAB_DEPTH - clearance
    z = ground.height(np.asarray(course.coords)[[0, -1]])
    floor_z = min(float(z.mean()), limit)
    mesh = Mesh(
        np.c_[seed.vertices[:, :2], np.full(len(seed.vertices), floor_z)],
        seed.triangles,
    )

    stairs, seams = [], []
    for arm, levels, outer in (
        (substring(course, 0, first), (z[0], floor_z), 0),
        (substring(course, last, course.length), (floor_z, z[-1]), 1),
    ):

        def heights(points, arm=arm, levels=levels):
            station = shapely.line_locate_point(arm, shapely.points(points))
            return np.interp(station, (0, arm.length), levels)

        flight = fit_stairway(
            arm, walk.width, heights, max_risers=MAXIMUM_FLIGHT_RISERS
        )
        if (
            flight is None
            or flight.footprint.intersection(blocked).area > 1e-7
            or not _ground_port(flight.ports[outer], ground)
        ):
            return None
        seam = shapely.LineString(flight.ports[1 - outer].edge)
        if not area.boundary.buffer(2e-6).covers(seam):
            return None
        stairs.append(flight)
        seams.append(seam)
    footprint = shapely.union_all(
        [area, *(flight.footprint for flight in stairs)], grid_size=1e-6
    )
    if not ground.extent.covers(footprint):
        return None
    shell = PassageRoute(
        middle,
        station,
        sections,
        area,
        (),
        np.full(len(station), -np.inf),
        "sidewalk",
        (),
    )
    floor = Passage(
        shell,
        SurfaceSampler(mesh, xy_tolerance_m=2e-6, height_tolerance_m=3e-6),
        shapely.boundary(shapely.polygons(mesh.vertices[mesh.triangles, :2])),
        side_openings=tuple(seams),
    )
    reservations = (
        (mesh, covered, clearance),
        *(row for flight in stairs for row in _covered_treads(flight, deck, clearance)),
    )
    return SteppedWalkCut(floor, tuple(stairs), footprint, reservations)
