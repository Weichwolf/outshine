"""Trace and attach observed ground approaches along the fitted fork exits."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .road_connection import MAXIMUM_SECTIONS
from .road_forks import ForkCourse, _at_grade, _course, _motorway_edges
from .route_tiles import geography


@dataclass(frozen=True, slots=True)
class RoadForkInlet:
    course: ForkCourse
    receiver: int


def _outdoor_road(node):
    family, layer, structure, floor, indoor = node.domain
    return (
        family == "land"
        and layer is not None
        and structure in ("", "bridge")
        and not floor
        and not indoor
        and node.cut is None
    )


def _observed_connection(start, end, owners):
    return (start, end) in owners or (
        start.point == end.point and start.domain != end.domain
    )


def _ground_lead(node, upstream, owners):
    lead = [node]
    seen = {node}
    way = None
    while len(lead) < MAXIMUM_SECTIONS:
        previous = [
            candidate
            for candidate in upstream[lead[-1]]
            if _at_grade(candidate) and (candidate, lead[-1]) in owners
        ]
        if len(previous) != 1:
            break
        (candidate,) = previous
        owner = owners[candidate, lead[-1]][0]
        if candidate in seen or (way is not None and owner != way):
            break
        lead.append(candidate)
        seen.add(candidate)
        way = owner
    return lead[::-1]


def _inlet_paths(merge, extra, upstream, owners, receivers):
    next_nodes = {extra: merge}
    pending = [extra]
    for node in pending:
        if _at_grade(node):
            lead = _ground_lead(node, upstream, owners)
            if len(lead) > 1:
                while node != merge:
                    node = next_nodes[node]
                    lead.append(node)
                yield tuple(lead)
            continue
        previous = sorted(
            upstream[node] - receivers,
            key=lambda candidate: (candidate.point, candidate.domain),
        )
        for candidate in previous:
            if (
                len(pending) < MAXIMUM_SECTIONS
                and candidate not in next_nodes
                and _outdoor_road(candidate)
                and _observed_connection(candidate, node, owners)
            ):
                next_nodes[candidate] = node
                pending.append(candidate)


def _exit_nodes(seat, project):
    if seat.deck is None:
        end = seat.axis.length - seat.course.sections[-1][2].length
    else:
        exposed = seat.axis.difference(seat.deck.footprint)
        if exposed.geom_type != "LineString" or exposed.is_empty:
            return ()
        end = seat.course.axis.project(shapely.Point(exposed.coords[-1]))
    xy = project(*np.asarray([geography(node.point) for node in seat.course.nodes]).T)
    stations = shapely.line_locate_point(seat.course.axis, shapely.points(xy))
    return tuple(
        node
        for node, station in zip(seat.course.nodes, stations, strict=True)
        if station < end - CONTACT_TOLERANCE_M
    )


def road_fork_inlets(graph, fork, seats, project):
    """Return nested inlets along the built reaches of the exits."""
    receivers = tuple(_exit_nodes(seat, project) for seat in seats)
    if not all(receivers):
        return ()
    occupied = set(fork.stem.nodes).union(
        *(seat.course.nodes for seat in seats), fork.inlet.nodes
    )
    owners = _motorway_edges(graph)
    upstream = defaultdict(set)
    for start, end in graph.connections("motor"):
        upstream[end].add(start)
    paths = set()
    for nodes in receivers:
        for _, merge in pairwise(nodes):
            for extra in upstream[merge] - occupied:
                if _outdoor_road(extra) and _observed_connection(extra, merge, owners):
                    paths.update(_inlet_paths(merge, extra, upstream, owners, occupied))

    def course_length(nodes):
        xy = project(*np.asarray([geography(node.point) for node in nodes]).T)
        return np.linalg.norm(np.diff(xy, axis=0), axis=1).sum()

    assigned = {node: i for i, nodes in enumerate(receivers) for node in nodes[1:]}
    inlets = []
    for nodes in sorted(
        paths,
        key=lambda chain: (course_length(chain), tuple(node.point for node in chain)),
    ):
        end = next(i for i, node in enumerate(nodes) if node in assigned)
        course = _course(nodes[: end + 1], owners, project)
        if course is not None:
            inlets.append(RoadForkInlet(course, assigned[nodes[end]]))
            assigned.update(
                (node, len(seats) + len(inlets) - 1) for node in nodes[:end]
            )
    return tuple(inlets)
