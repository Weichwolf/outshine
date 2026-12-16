"""Find retained pavement ties on every road served by a ramp terminal."""

from collections import defaultdict
from itertools import pairwise

from shapely.ops import substring

from outshine.architecture.transport.bridge_approaches import DESIGN_TIE_IN_M
from outshine.architecture.transport.road_connection import MAXIMUM_SECTIONS
from outshine.architecture.transport.road_deck_connection import (
    GroundJunctionArm,
    ground_port_combinations,
    ground_port_stations,
)
from outshine.architecture.transport.road_forks import _at_grade, _course, _road_flow
from outshine.architecture.transport.road_grade_contacts import APPROACH_SLOPE_SAMPLE_M
from outshine.architecture.transport.road_grades import GRADE_LIMITS, carriageway_width
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import route_area

from .road_connection_repairs import independent_ground_carriageways


def _ground_owners(graph):
    owners = defaultdict(set)
    for path in graph.bridge_road_paths:
        tags = path.attributes.tags
        if "motor" not in path.attributes.public_modes:
            continue
        owner = (path.source[1], path.attributes.domain[1], tags)
        for a, b in pairwise(path.nodes):
            if _at_grade(a) and _at_grade(b) and a.point != b.point:
                owners[a, b].add(owner)
                owners[b, a].add(owner)
    return {edge: next(iter(rows)) for edge, rows in owners.items() if len(rows) == 1}


def _arm_nodes(start, neighbor, owner, upstream, downstream, owners):
    nodes = [start, neighbor]
    seen = set(nodes)
    while len(nodes) < MAXIMUM_SECTIONS:
        tip, past = nodes[-1], nodes[-2]
        peers = (upstream[tip] | downstream[tip]) - {past}
        if tip.cut is not None or len(peers) != 1:
            break
        (point,) = peers
        if point in seen or owners.get((tip, point)) != owner:
            break
        seen.add(point)
        nodes.append(point)
    return nodes


def _preferred_ties(approach, width, stations, preserved):
    first, last = stations[0], stations[-1]
    middle = stations[(len(stations) - 1) // 2]
    if first == last or preserved.is_empty:
        return last, middle, first

    def overlap(tie):
        prefix = route_area(substring(approach, 0, tie), width)
        return prefix.intersection(preserved).area

    baseline = overlap(first) + CONTACT_TOLERANCE_M**2
    preferred = next(tie for tie in reversed(stations) if overlap(tie) <= baseline)
    return preferred, last, middle, first


def ground_departure_junctions(exit, graph, project, pavement, *, features=()):
    if graph is None or len(exit.course.nodes) < 2:
        return
    previous, junction = exit.course.nodes[-2:]
    if junction.cut is not None or not _at_grade(junction):
        return
    upstream, downstream = _road_flow(graph)
    arms = (upstream[junction] | downstream[junction]) - {previous}
    if len(arms) < 2:
        return
    owners = _ground_owners(graph)
    replaced = {way for way, level, _ in exit.course.sections if level == 0}
    arms = sorted(arms, key=lambda item: (item.point, item.domain))
    for neighbor in arms:
        if (junction, neighbor) in owners:
            replaced.add(owners[junction, neighbor][0])
    choices = []
    for neighbor in arms:
        owner = owners.get((junction, neighbor))
        if owner is None:
            return
        way, _, tags = owner
        if way is None:
            return
        attrs = dict(tags)
        width = carriageway_width(attrs)
        grade = GRADE_LIMITS.get(attrs.get("class"))
        if width is None or grade is None:
            return
        nodes = _arm_nodes(junction, neighbor, owner, upstream, downstream, owners)
        arm = _course(nodes, owners, project)
        if arm is None:
            return
        reach = min(arm.axis.length, DESIGN_TIE_IN_M + 2 * APPROACH_SLOPE_SAMPLE_M)
        approach = substring(arm.axis, 0, reach)
        stations = ground_port_stations(
            approach.reverse(), width, pavement, grade, refine_start=True
        )
        if not stations:
            return
        preserved = independent_ground_carriageways(
            features, route_area(approach, 2 * width), replaced
        )
        ties = sorted(reach - station for station in stations)
        sampled = _preferred_ties(approach, width, ties, preserved)
        choices.append(
            tuple(
                GroundJunctionArm(approach, width, grade, way, station)
                for station in dict.fromkeys(sampled)
            )
        )
    yield from ground_port_combinations(choices, 6)
