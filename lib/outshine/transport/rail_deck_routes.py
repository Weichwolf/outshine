"""Trace physical rail courses across mapped bridge mouths."""

from collections import defaultdict
from itertools import chain

from .rail_routes import project_rail_courses, trace_rail_chains
from .rail_turnouts import track_layout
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
