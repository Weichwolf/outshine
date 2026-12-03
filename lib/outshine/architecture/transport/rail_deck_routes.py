"""Trace physical rail courses across mapped bridge mouths."""

from collections import defaultdict
from dataclasses import replace
from itertools import chain

import shapely
from shapely.ops import substring

from .rail_routes import project_rail_courses, trace_rail_chains
from .rail_turnouts import common_switch_stem, track_layout
from .route_tiles import opposing_spokes

_GROUND = ("rail", 0, "", "", False)


def _bridge(domain):
    mode, level, structure, floor, indoor = domain
    return (
        mode == "rail"
        and level is not None
        and level > 0
        and (structure, floor, indoor) == ("bridge", "", False)
    )


def deck_turnout_courses(courses, portals, turnout):
    structure_nodes = {
        portal.ground: portal.structure
        for portal in portals
        if portal.ground.domain == _GROUND
        and _bridge(portal.structure.domain)
        and "rail" in portal.enter_modes & portal.exit_modes
    }
    matched = []
    for exit in (turnout.main, turnout.branch):
        mouth = exit.coords[-1]
        continuations = [
            (
                i,
                nodes if side == 0 else nodes[::-1],
                axis if side == 0 else axis.reverse(),
            )
            for i, (nodes, axis) in enumerate(courses)
            for side in (0, -1)
            if axis.coords[side] == mouth and nodes[side] in structure_nodes
        ]
        if len(continuations) != 1:
            return None
        (continuation,) = continuations
        matched.append((exit, *continuation))
    (_, main_index, main_nodes, _), (_, branch_index, branch_nodes, _) = matched
    junction = structure_nodes[main_nodes[0]]
    if (
        main_index == branch_index
        or junction.domain != structure_nodes[branch_nodes[0]].domain
    ):
        return None
    station = common_switch_stem(turnout.main, turnout.branch) / 2
    if station <= 0:
        return None
    stem = substring(turnout.main, 0, station)
    pivot = shapely.Point(stem.coords[-1])
    attached = [((replace(junction, cut=()), junction), stem)]
    for exit, _, nodes, axis in matched:
        prefix = substring(exit, exit.project(pivot), exit.length)
        continuous = shapely.LineString(
            [pivot.coords[0], *prefix.coords[1:], *axis.coords[1:]]
        )
        attached.append(((junction, *nodes), continuous))
    remaining = tuple(
        course
        for i, course in enumerate(courses)
        if i not in (main_index, branch_index)
    )
    return (*remaining, *attached)


def _crossing_pairs(paths, aliases):
    ends = defaultdict(list)
    for path in paths:
        crossover = ("service", "crossover") in path.attributes.tags
        for a, b in ((path.nodes[0], path.nodes[1]), (path.nodes[-1], path.nodes[-2])):
            if a.cut is None:
                ends[a.point].append((a, b, crossover))
    for contacts in ends.values():
        if len(contacts) != 4 or any(a in aliases for a, _, _ in contacts):
            continue
        by_role = {
            (_bridge(a.domain), crossover): (a, b) for a, b, crossover in contacts
        }
        if len(by_role) != 4:
            continue
        ground = tuple(by_role[False, crossover] for crossover in (False, True))
        deck = tuple(by_role[True, crossover] for crossover in (False, True))
        if ground[0][0] != ground[1][0] or deck[0][0] != deck[1][0]:
            continue
        pairs = tuple((b, a, d) for (a, b), (_, d) in zip(ground, deck, strict=True))
        if all(opposing_spokes(a.point, b.point, d.point) for b, a, d in pairs):
            yield deck[0][0], pairs


def bridge_track_layout(graph, project, allowance):
    geometry = graph.deck_rail_geometry
    joined_paths = graph.rail_paths if geometry is None else geometry.paths
    paths = tuple(
        path
        for path in joined_paths
        if path.attributes.kind == "rail"
        and (path.attributes.domain == _GROUND or _bridge(path.attributes.domain))
    )
    aliases = {
        portal.structure: portal.ground
        for portal in graph.portals
        if portal.ground.domain == _GROUND
        and _bridge(portal.structure.domain)
        and "rail" in portal.enter_modes | portal.exit_modes
    }
    crossing_pairs = []
    for deck, pairs in _crossing_pairs(paths, aliases):
        aliases[deck] = pairs[0][1]
        crossing_pairs.extend(pairs)
    nodes = tuple(tuple(aliases.get(n, n) for n in path.nodes) for path in paths)
    joints = (tuple(aliases.get(n, n) for n in pair) for pair in crossing_pairs)
    courses = project_rail_courses(trace_rail_chains(nodes), project)
    return track_layout(courses, allowance, continuities=chain(nodes, joints))
