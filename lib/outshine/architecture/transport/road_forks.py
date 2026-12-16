"""Recover one-way elevated road splits from directed source evidence."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import groupby, pairwise

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .road_connection import MAXIMUM_SECTIONS
from .road_grade_contacts import APPROACH_SLOPE_SAMPLE_M
from .route_records import RouteFrontier, RouteNode
from .route_tiles import geography
from .viaducts import Viaduct


@dataclass(frozen=True, slots=True)
class ForkCourse:
    axis: shapely.LineString
    sections: tuple[tuple[int, int, shapely.LineString], ...]
    nodes: tuple[RouteNode, ...]


@dataclass(frozen=True, slots=True)
class RoadFork:
    inlet: ForkCourse
    stem: ForkCourse
    exits: tuple[ForkCourse, ForkCourse]
    tags: tuple


@dataclass(frozen=True, slots=True)
class LinkedRoadFork:
    upstream: RoadFork
    direct: ForkCourse
    connector: ForkCourse
    branches: tuple[ForkCourse, ForkCourse]
    inlets: tuple[tuple[RouteNode, RouteNode], ...]
    frontiers: tuple[RouteFrontier, ...]


@dataclass(frozen=True, slots=True)
class RoadForkExit:
    course: ForkCourse
    axis: shapely.LineString
    deck: Viaduct | None = None
    ground_section_count: int = 1


def _motorway_edges(graph):
    owners = defaultdict(set)
    for path in graph.bridge_road_paths:
        attributes = path.attributes
        if (
            attributes.kind != "motorway"
            or len(attributes.directions) != 1
            or "motor" not in attributes.public_modes
        ):
            continue
        direction = attributes.directions[0]
        for start, end in pairwise(path.nodes[::direction]):
            owners[start, end].add(
                (path.source[1], attributes.domain[1], attributes.tags)
            )
    return {
        key: next(iter(values)) for key, values in owners.items() if len(values) == 1
    }


def _at_grade(node):
    return node.domain == ("land", 0, "", "", False)


def _outdoor_deck(node):
    region, layer, role, floor, indoor = node.domain
    return (
        region == "land"
        and layer is not None
        and role == "bridge"
        and not floor
        and not indoor
    )


def _edge_in_domain(a, b, owners, belongs):
    return (
        belongs(a)
        and belongs(b)
        and ((a, b) in owners or (a.point == b.point and a.domain != b.domain))
    )


def _trace(first, next_nodes, belongs, owners, *, reverse=False, reciprocal=None):
    course, seen = list(first), set(first)
    while len(course) < MAXIMUM_SECTIONS:
        if reciprocal is not None and reciprocal[course[-1]] != {course[-2]}:
            break
        successors = next_nodes[course[-1]]
        if len(successors) != 1:
            break
        node = next(iter(successors))
        edge = (node, course[-1]) if reverse else (course[-1], node)
        if not _edge_in_domain(*edge, owners, belongs):
            break
        if node in seen:
            return ()
        seen.add(node)
        course.append(node)
    return course[::-1] if reverse else course


def _course(nodes, owners, project):
    intervals = [
        (a, b, owners.get((a, b))) for a, b in pairwise(nodes) if a.point != b.point
    ]
    if not intervals or any(owner is None for _, _, owner in intervals):
        return None
    projected = project(
        *np.asarray(
            [
                geography(intervals[0][0].point),
                *(geography(b.point) for _, b, _ in intervals),
            ]
        ).T
    )
    axis = shapely.LineString(projected)
    if not axis.is_simple:
        return None
    sections = []
    for (way, layer), group in groupby(
        enumerate(intervals), key=lambda item: item[1][2][:2]
    ):
        stations = [index for index, _ in group]
        points = projected[stations[0] : stations[-1] + 2]
        sections.append((way, layer, shapely.LineString(points)))
    return ForkCourse(axis, tuple(sections), tuple(nodes))


def _road_flow(graph):
    upstream, downstream = defaultdict(set), defaultdict(set)
    for start, end in graph.connections("motor"):
        downstream[start].add(end)
        upstream[end].add(start)
    return upstream, downstream


def _fork_branches(split, downstream, owners):
    exits = downstream[split]
    if len(exits) != 2 or not all((split, node) in owners for node in exits):
        return ()
    branches = tuple(
        _trace((split, node), downstream, _outdoor_deck, owners)
        for node in sorted(exits, key=lambda node: (node.point, node.domain))
        if _outdoor_deck(node)
    )
    if (
        len(branches) != 2
        or not all(branches)
        or set(branches[0][1:]) & set(branches[1][1:])
    ):
        return ()
    return branches


def mapped_road_forks(graph, project, extent):
    enters = tuple(
        portal
        for portal in graph.portals
        if "motor" in portal.enter_modes
        and _at_grade(portal.ground)
        and _outdoor_deck(portal.structure)
        and shapely.contains_xy(extent, *project(*geography(portal.structure.point))[0])
    )
    if not enters:
        return
    owners = _motorway_edges(graph)
    upstream, downstream = _road_flow(graph)
    for portal in enters:
        ground = [
            node
            for node in upstream[portal.ground]
            if node.point == portal.ground_next and (node, portal.ground) in owners
        ]
        raised = [
            node
            for node in downstream[portal.structure]
            if node.point == portal.structure_next
            and (portal.structure, node) in owners
        ]
        if len(ground) != 1 or len(raised) != 1:
            continue
        stem = _trace((portal.structure, raised[0]), downstream, _outdoor_deck, owners)
        if not stem or any(
            upstream[node] != {previous} for previous, node in pairwise(stem)
        ):
            continue
        branches = _fork_branches(stem[-1], downstream, owners)
        if not branches:
            continue
        inlet = _trace(
            (portal.ground, ground[0]),
            upstream,
            _at_grade,
            owners,
            reverse=True,
            reciprocal=downstream,
        )
        if not inlet:
            continue
        entry, trunk, first, second = (
            _course(nodes, owners, project) for nodes in (inlet, stem, *branches)
        )
        if all(part is not None for part in (entry, trunk, first, second)):
            yield RoadFork(
                entry, trunk, (first, second), owners[portal.structure, raised[0]][2]
            )


def mapped_linked_road_forks(graph, project, forks):
    if not forks:
        return
    owners = _motorway_edges(graph)
    upstream, downstream = _road_flow(graph)
    frontiers = defaultdict(list)
    for frontier in graph.frontiers:
        frontiers[frontier.node, frontier.source[1]].append(frontier)
    for fork in forks:
        a, b = fork.exits
        nested = (
            _fork_branches(a.nodes[-1], downstream, owners),
            _fork_branches(b.nodes[-1], downstream, owners),
        )
        if bool(nested[0]) == bool(nested[1]):
            continue
        direct, connector = (b, a) if nested[0] else (a, b)
        branches = tuple(
            _course(nodes, owners, project) for nodes in (nested[0] or nested[1])
        )
        if any(branch is None for branch in branches):
            continue
        courses = (fork.stem, direct, connector, *branches)
        route_nodes = (
            *fork.stem.nodes,
            *(node for course in courses[1:] for node in course.nodes[1:]),
        )
        nodes = set(route_nodes)
        if len(nodes) != len(route_nodes):
            continue
        internal_edges = {edge for course in courses for edge in pairwise(course.nodes)}
        entry = fork.inlet.nodes[-1], fork.stem.nodes[0]
        inlets = tuple(
            sorted(
                (
                    (start, end)
                    for end in nodes
                    for start in upstream[end]
                    if (start, end) not in internal_edges and (start, end) != entry
                ),
                key=lambda edge: tuple((node.point, node.domain) for node in edge),
            )
        )
        boundaries = tuple(
            frontier
            for course in (direct, *branches)
            for frontier in frontiers[course.nodes[-1], course.sections[-1][0]]
        )
        yield LinkedRoadFork(fork, direct, connector, branches, inlets, boundaries)


def _deck_exit(course, pavements, width):
    seats = []
    station = 0.0
    for way, layer, section in course.sections:
        for deck in pavements.get((way, layer), ()):
            for contact in shapely.get_parts(section.intersection(deck.pavement)):
                if contact.geom_type != "LineString" or contact.length < 2 * width:
                    continue
                ends = shapely.points((contact.coords[0], contact.coords[-1]))
                at = station + shapely.line_locate_point(section, ends).min()
                inset = min(6 * APPROACH_SLOPE_SAMPLE_M, contact.length / 2)
                seats.append((at, deck, at + inset))
        station += section.length
    if not seats:
        return None
    start, deck, finish = min(seats, key=lambda seat: (seat[0], -seat[2]))
    if any(
        other is not deck and at - start <= CONTACT_TOLERANCE_M
        for at, other, _ in seats
    ):
        return None
    return RoadForkExit(course, substring(course.axis, 0, finish), deck)


def _ground_exit(branch, portals, outgoing, owners, project):
    matches = [
        portal
        for portal in portals
        if portal.structure == branch.nodes[-1] and "motor" in portal.exit_modes
    ]
    if len(matches) != 1 or not _at_grade(matches[0].ground):
        return None
    (portal,) = matches
    receivers = [
        node
        for node in outgoing[portal.ground]
        if node.point == portal.ground_next
        and _at_grade(node)
        and (portal.ground, node) in owners
    ]
    if len(receivers) != 1:
        return None
    (receiver,) = receivers
    ground = _trace((portal.ground, receiver), outgoing, _at_grade, owners)
    if not ground:
        return None
    way = owners[portal.ground, receiver][0]
    stop = next(
        (i for i, edge in enumerate(pairwise(ground)) if owners[edge][0] != way),
        len(ground) - 1,
    )
    course = _course((*branch.nodes, *ground[: stop + 1]), owners, project)
    return RoadForkExit(course, course.axis) if course is not None else None


def road_fork_exits(fork, graph, project, decks, way_by_geometry, width):
    return road_course_exits(fork.exits, graph, project, decks, way_by_geometry, width)


def ground_exit_continuations(exits, graph, project):
    """Offer farther ties along the observed motorway until its first ground junction."""
    if all(exit.deck is not None for exit in exits):
        return
    upstream, downstream = _road_flow(graph)
    owners = _motorway_edges(graph)

    def ground_node(node):
        return node.cut is None and _at_grade(node)

    for index, exit in enumerate(exits):
        nodes = exit.course.nodes
        if (
            exit.deck is not None
            or len(nodes) < 2
            or not all(ground_node(node) for node in nodes[-2:])
        ):
            continue
        continued = _trace(
            nodes[-2:], downstream, ground_node, owners, reciprocal=upstream
        )
        if len(continued) < 3 or set(nodes[:-2]).intersection(continued[2:]):
            continue
        course = _course((*nodes[:-2], *continued), owners, project)
        if course is not None:
            added = len(course.sections) - len(exit.course.sections)
            yield (
                *exits[:index],
                RoadForkExit(
                    course,
                    course.axis,
                    ground_section_count=exit.ground_section_count + added,
                ),
                *exits[index + 1 :],
            )


def road_course_exits(courses, graph, project, decks, way_by_geometry, width):
    pavements = defaultdict(list)
    for deck in decks:
        if not isinstance(deck, Viaduct) or deck.outline_id is None:
            continue
        ways = {
            way_by_geometry[key] for key in deck.carriageways if key in way_by_geometry
        }
        for way in ways:
            pavements[way, deck.outline_layer].append(deck)
    exits = tuple(_deck_exit(course, pavements, width) for course in courses)
    if any(exit is None for exit in exits):
        outgoing = defaultdict(set)
        for start, end in graph.connections("motor"):
            outgoing[start].add(end)
        owners = _motorway_edges(graph)
        exits = tuple(
            exit or _ground_exit(branch, graph.portals, outgoing, owners, project)
            for exit, branch in zip(exits, courses, strict=True)
        )
    return exits if all(exit is not None for exit in exits) else ()
