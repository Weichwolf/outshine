"""Move an ordinary crosswalk to a clear, walkable strip under a through deck."""

from dataclasses import dataclass
from math import ceil
from time import monotonic

import numpy as np
import shapely

from outshine.terrain.ground_surface import (
    GroundRouteReplacement,
    at_grade_width,
    route_area,
)

from .bridge_ground_crossings import ordinary_crosswalk
from .bridge_walk_sharing import (
    MAXIMUM_DETOUR_M,
    has_dependent_walk,
    walk_section,
)
from .walk_graph import local_walk_graph, nearest_walk_junction, walk_detour_path


@dataclass(frozen=True, slots=True)
class RelocatedWalk:
    replacement: GroundRouteReplacement
    course: shapely.LineString
    width: float
    banks: shapely.Geometry
    added_distance_m: float
    tags: tuple = ()

    @property
    def properties(self):
        if self.tags:
            return dict(self.tags) | {"width": self.width}
        return {
            "class": "path",
            "subclass": "footway",
            "surface": "paved",
            "width": self.width,
        }


def _nearby_walks(routes, width, area, deck):
    return tuple(
        fragment
        for geometry, tags in routes
        if ordinary_crosswalk(tags) and (at_grade_width(tags) or 0) >= width
        for fragment in shapely.get_parts(geometry.intersection(area).difference(deck))
        if fragment.geom_type == "LineString" and not fragment.is_empty
    )


def _endpoint_ports(course, width, lines):
    support = shapely.union_all([route_area(line, width) for line in (*lines, course)])
    core = shapely.get_parts(support.buffer(2e-6).buffer(-width * 5 / 12 - 2e-6))
    lookup = shapely.STRtree(lines)
    ports = []
    for station, inner in (
        (0, width),
        (course.length, course.length - width),
    ):
        end = course.interpolate(station)
        near = lookup.query_nearest(end, max_distance=width / 2)
        if not len(near):
            return ()
        line = lookup.geometries[near.min()]
        port = line.interpolate(line.project(end))
        approach = course.interpolate(inner)
        if not np.any(shapely.covers(core, port) & shapely.covers(core, approach)):
            return ()
        ports.append(port.coords[0])
    return tuple(ports)


def _crossing_course(center, across, deck, sidewalks):
    rays = shapely.linestrings(
        np.stack(
            (
                np.repeat(center[None], 2, axis=0),
                center
                + across
                * np.array([-MAXIMUM_DETOUR_M / 2, MAXIMUM_DETOUR_M / 2])[:, None],
            ),
            axis=1,
        )
    )
    ends = []
    for ray in rays:
        nearby = sidewalks.query(ray, "intersects")
        contacts = shapely.get_coordinates(
            shapely.intersection(sidewalks.geometries[nearby], ray)
        )
        if not len(contacts):
            return None
        nearest = contacts[np.linalg.norm(contacts - center, axis=1).argmin()]
        if deck.covers(shapely.Point(nearest)):
            return None
        ends.append(nearest)
    return shapely.LineString(ends)


def relocate_walk(layout, original, routes, blocked, access, accept, deadline):
    if original.replaceable_source is None:
        return None
    deck = layout.footprint
    reach = MAXIMUM_DETOUR_M / 2
    area = original.span.envelope.buffer(reach)
    local = tuple(routes.query(area) if hasattr(routes, "query") else routes)
    lines = _nearby_walks(local, original.width, area, deck)
    graph = local_walk_graph(lines, original.width)
    junctions = tuple(
        nearest_walk_junction(graph, xy)
        for xy in (original.span.coords[0], original.span.coords[-1])
    )
    course = walk_section(original, junctions) if all(junctions) else None
    if course is None:
        course = original.course
    if course.length > MAXIMUM_DETOUR_M:
        return None
    if access.query(
        course, "dwithin", distance=original.width / 12
    ).size or has_dependent_walk(course, original, local):
        return None
    lines = tuple(
        part
        for line in lines
        for part in shapely.get_parts(line.difference(course, grid_size=1e-6))
        if part.geom_type == "LineString" and not part.is_empty
    )
    ports = _endpoint_ports(course, original.width, lines)
    if not ports:
        return None
    sidewalks = shapely.STRtree(lines)
    axis = layout.axes[0]
    station = axis.project(original.span.centroid)
    step = original.width / 8
    for i in range(1, ceil(reach / step)):
        for direction in (-1, 1):
            if monotonic() >= deadline:
                return None
            offset = station + direction * step * i
            if not step < offset < axis.length - step:
                continue
            center = np.asarray(axis.interpolate(offset).coords[0])
            forward = np.subtract(
                axis.interpolate(offset + step).coords[0],
                axis.interpolate(offset - step).coords[0],
            )
            across = forward[::-1] * [-1, 1] / np.linalg.norm(forward)
            if np.dot(np.subtract(ports[1], ports[0]), across) < 0:
                across = -across
            moved = _crossing_course(center, across, deck, sidewalks)
            if moved is None or moved.length > course.length + MAXIMUM_DETOUR_M:
                continue
            pavement = route_area(moved, original.width)
            if pavement.intersection(blocked).area > 1e-7 or not accept(pavement):
                continue
            graph = local_walk_graph(lines, original.width, (*ports, *moved.coords))
            old = np.round(ports, 6)
            new = np.round(moved.coords, 6)
            cap = course.length + MAXIMUM_DETOUR_M - moved.length
            detours = tuple(
                walk_detour_path(graph, tuple(a), tuple(b), cap)
                for a, b in zip(old, new, strict=True)
            )
            if any(path is None for path in detours):
                continue
            added = moved.length + sum(path.length for path in detours) - course.length
            banks = shapely.union_all(
                [route_area(path, original.width) for path in detours]
            )
            if added <= MAXIMUM_DETOUR_M and accept(banks):
                return RelocatedWalk(
                    GroundRouteReplacement(original.replaceable_source, course),
                    moved,
                    original.width,
                    banks,
                    added,
                )
    return None
