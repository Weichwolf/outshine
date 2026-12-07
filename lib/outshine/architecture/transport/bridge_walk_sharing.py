"""Share a pedestrian crossing through connected approaches on both banks."""

from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import pairwise
from math import dist

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import GroundRouteReplacement, at_grade_width

from .bridge_ground_crossings import GroundWalkCrossing, ordinary_crosswalk

MAXIMUM_DETOUR_M = 60.0
MAXIMUM_LOCAL_WALK_VERTICES = 256
NODE_PRECISION_M = 1e-6


@dataclass(frozen=True, slots=True)
class SharedWalkCrossing:
    omitted: GroundWalkCrossing
    receiver: GroundWalkCrossing
    replacement: GroundRouteReplacement
    retained: shapely.LineString
    approaches: tuple[shapely.LineString, shapely.LineString]
    added_distance_m: float


def local_walk_graph(lines, width, anchors=()):
    vertices = np.unique(shapely.get_coordinates(lines), axis=0)
    if not 0 < len(vertices) <= MAXIMUM_LOCAL_WALK_VERTICES:
        return {}
    if len(anchors):
        vertices = np.vstack((vertices, anchors))
    # Leave most of the common tread width available at a joined source endpoint.
    snapped = shapely.snap(lines, shapely.MultiPoint(vertices), width / 12)
    network = shapely.union_all(snapped, grid_size=NODE_PRECISION_M)
    links = defaultdict(set)
    for line in shapely.get_parts(network):
        if line.geom_type == "LineString":
            for a, b in pairwise(line.coords):
                links[a].add(b)
                links[b].add(a)
    return links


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


def nearest_walk_junction(graph, point):
    start = tuple(np.round(point, 6))
    here, previous = start, None
    visited = set()
    while here not in visited:
        visited.add(here)
        neighbors = graph.get(here, ())
        if len(neighbors) > 2:
            return here
        onward = set(neighbors) - {previous}
        if len(onward) != 1:
            return None
        previous, here = here, next(iter(onward))
    return None


def walk_detour_path(graph, start, finish, limit):
    if start == finish:
        return shapely.LineString()
    queue, distance, previous = [(0.0, start)], {start: 0.0}, {}
    while queue:
        cost, node = heappop(queue)
        if node == finish:
            path = [node]
            while path[-1] != start:
                path.append(previous[path[-1]])
            return shapely.LineString(path[::-1])
        if cost > distance[node]:
            continue
        for neighbor in graph.get(node, ()):
            length = cost + dist(node, neighbor)
            if length <= limit and length < distance.get(neighbor, float("inf")):
                distance[neighbor] = length
                previous[neighbor] = node
                heappush(queue, (length, neighbor))
    return None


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
