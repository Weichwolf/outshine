"""Share a pedestrian crossing through connected approaches on both banks."""

from dataclasses import dataclass
from math import dist

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import GroundRouteReplacement, at_grade_width

from .bridge_ground_crossings import GroundWalkCrossing, ordinary_crosswalk
from .walk_graph import (
    NODE_PRECISION_M,
    local_walk_graph,
    nearest_walk_junction,
    walk_detour_path,
)

MAXIMUM_DETOUR_M = 60.0


@dataclass(frozen=True, slots=True)
class SharedWalkCrossing:
    omitted: GroundWalkCrossing
    receiver: GroundWalkCrossing
    replacement: GroundRouteReplacement
    retained: shapely.LineString
    approaches: tuple[shapely.LineString, shapely.LineString]
    added_distance_m: float


def _walk_graph(area, deck, routes, width):
    lines = []
    for geometry, tags in routes:
        if not ordinary_crosswalk(tags) or (at_grade_width(tags) or 0) < width:
            continue
        lines.extend(
            part
            for part in shapely.get_parts(geometry.intersection(area).difference(deck))
            if part.geom_type == "LineString" and not part.is_empty
        )
    return local_walk_graph(lines, width)


def walk_section(walk, junctions):
    points = shapely.points(junctions)
    if not shapely.dwithin(points, walk.course, walk.width / 12).all():
        return None
    first, last = np.sort(shapely.line_locate_point(walk.course, points))
    cut = substring(walk.course, first, last)
    if cut.geom_type != "LineString" or not cut.buffer(NODE_PRECISION_M).covers(
        walk.span
    ):
        return None
    return cut


def has_dependent_walk(cut, omitted, routes):
    radius = omitted.width / 12
    interior = cut.buffer(radius, cap_style="flat").difference(
        cut.boundary.buffer(2 * radius)
    )
    for geometry, tags in routes:
        if tags.get("class") != "path" or not geometry.intersects(interior):
            continue
        if any(
            not part.equals(omitted.course) and part.intersects(interior)
            for part in shapely.get_parts(geometry)
        ):
            return True
    return False


def share_walk_crossing(deck, omitted, receiver, routes, protected, access):
    if omitted.replaceable_source is None or receiver.replaceable_source is None:
        return None
    if (
        receiver.width < omitted.width
        or omitted.span.distance(receiver.span) > MAXIMUM_DETOUR_M / 2
    ):
        return None
    area = shapely.union_all((omitted.span, receiver.span)).envelope.buffer(
        MAXIMUM_DETOUR_M / 2
    )
    routes = tuple(routes.query(area) if hasattr(routes, "query") else routes)
    graph = _walk_graph(area, deck, routes, omitted.width)
    omitted_ends, receiver_ends = (
        tuple(
            nearest_walk_junction(graph, point)
            for point in (walk.span.coords[0], walk.span.coords[-1])
        )
        for walk in (omitted, receiver)
    )
    if any(point is None for point in (*omitted_ends, *receiver_ends)):
        return None
    cut = walk_section(omitted, omitted_ends)
    stay = walk_section(receiver, receiver_ends)
    if (
        cut is None
        or stay is None
        or cut.buffer(omitted.width / 2).intersects(protected)
        or access.query(cut, "dwithin", distance=omitted.width / 12).size
        or has_dependent_walk(cut, omitted, routes)
    ):
        return None
    receiver_ends = min(
        (receiver_ends, receiver_ends[::-1]),
        key=lambda ends: sum(
            dist(a, b) for a, b in zip(omitted_ends, ends, strict=True)
        ),
    )
    reachable = cut.length + MAXIMUM_DETOUR_M - stay.length
    if reachable < 0:
        return None
    approaches = tuple(
        walk_detour_path(graph, a, b, reachable)
        for a, b in zip(omitted_ends, receiver_ends, strict=True)
    )
    if any(path is None for path in approaches):
        return None
    added = stay.length + sum(p.length for p in approaches) - cut.length
    if added > MAXIMUM_DETOUR_M:
        return None
    return SharedWalkCrossing(
        omitted,
        receiver,
        GroundRouteReplacement(omitted.replaceable_source, cut),
        stay,
        approaches,
        added,
    )
