"""Trace rail courses through mapped contacts and tile joins."""

from collections import defaultdict
from itertools import pairwise

import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from shapely import LineString

from .rail_hardware import RailRecipe
from .rail_parameters import BALLAST_WIDTH, RAIL_CONTACT_TOLERANCE_M
from .route_tiles import geography, opposing_spokes


def rail_layer_footprints(parts):
    """Keep the mapped track layers even on a shared deck outline."""
    layers = defaultdict(list)
    for line, layer in parts:
        layers[layer].append(line.buffer(BALLAST_WIDTH / 2))
    return tuple(
        (layer, shapely.union_all(beds)) for layer, beds in sorted(layers.items())
    )


def connected_deck_courses(parts, mode):
    minimum_alignment = (
        np.cos(np.deg2rad(RailRecipe().maximum_turn_deg))
        if mode in {"light_rail", "tram"}
        else 0.94
    )
    ends = defaultdict(list)
    for i, (line, _) in enumerate(parts):
        for endpoint, neighbor in ((0, 1), (-1, -2)):
            point = line.coords[endpoint]
            tangent = np.subtract(line.coords[neighbor], point)
            ends[point].append((i, tangent / np.linalg.norm(tangent)))
    links = [
        (a, b)
        for contacts in ends.values()
        if len(contacts) == 2
        for (a, incoming), (b, outgoing) in [contacts]
        if parts[a][1] != parts[b][1] and incoming @ outgoing < -minimum_alignment
    ]
    start, stop = np.asarray(links, dtype=int).reshape(-1, 2).T
    graph = coo_matrix(
        (np.ones(len(links)), (start, stop)), shape=(len(parts), len(parts))
    )
    _, labels = connected_components(graph, directed=False)
    components = defaultdict(list)
    for label, part in zip(labels, parts, strict=True):
        components[label].append(part)
    for members in components.values():
        if len(members) == 1:
            yield members[0][0], tuple(members)
            continue
        course = shapely.line_merge(
            shapely.MultiLineString([line for line, _ in members])
        )
        if course.geom_type == "LineString" and course.is_simple and not course.is_ring:
            yield shapely.normalize(course), tuple(members)
        else:
            for part in members:
                yield part[0], (part,)


def _node_key(node):
    return node.point, node.domain, node.cut or ()


def _through(node, neighbors):
    if len(neighbors) != 2:
        return False
    a, b = neighbors
    return opposing_spokes(node.point, a.point, b.point)


def _ground_paths(graph, kind, mode, source_only):
    paths = graph.rail_paths if kind == "rail" and not source_only else graph.paths
    return (
        path
        for path in paths
        if path.attributes.kind == kind
        and path.attributes.domain[1:] == (0, "", "", False)
        and (mode is None or path.attributes.domain[0] == mode)
    )


def surface_rail_chains(graph, *, kind="rail", mode=None, source_only=False):
    return trace_rail_chains(
        path.nodes for path in _ground_paths(graph, kind, mode, source_only)
    )


def rail_course_topology(paths):
    links = defaultdict(set)
    for path in paths:
        for first, second in pairwise(path.nodes):
            links[first].add(second)
            links[second].add(first)
    continues = defaultdict(set)
    for path in paths:
        for before, node, after in zip(path.nodes, path.nodes[1:], path.nodes[2:]):
            if len(links[node]) > 2:
                continues[before, node].add(after)
                continues[after, node].add(before)
    return links, continues


def ground_rail_extensions(graph, project, *, kind="rail", mode="rail"):
    paths = tuple(_ground_paths(graph, kind, mode, False))
    links, continues = rail_course_topology(paths)
    nodes = tuple(links)
    if not nodes:
        return lambda line, reach: line
    positions = project(*np.asarray([geography(node.point) for node in nodes]).T)
    coords = dict(zip(nodes, map(tuple, positions), strict=True))
    edges = defaultdict(set)
    for node, neighbours in links.items():
        for other in neighbours:
            edges[coords[node], coords[other]].add((node, other))

    def extend(line, reach):
        tail = list(line.coords)
        ends = edges.get(tuple(tail[-2:]), ())
        length = line.length
        if length >= reach or len(ends) != 1:
            return line
        [(before, node)] = ends
        visited = {before}
        while length < reach and node.cut is None and node not in visited:
            visited.add(node)
            options = {
                other
                for other in links[node] - {before}
                if opposing_spokes(node.point, before.point, other.point)
            }
            proven = options.intersection(continues.get((before, node), ()))
            choices = proven or options
            if len(choices) != 1:
                break
            [after] = choices
            if after in visited:
                break
            tail.append(coords[after])
            length += np.linalg.norm(np.subtract(tail[-1], tail[-2]))
            before, node = node, after
        extended = LineString(tail)
        return extended if extended.is_simple and not extended.is_ring else line

    return extend


def trace_rail_chains(paths, *, split_at_turns=True):
    links = defaultdict(set)
    for nodes in paths:
        for a, b in pairwise(nodes):
            links[a].add(b)
            links[b].add(a)
    stops = {
        node
        for node, neighbors in links.items()
        if len(neighbors) != 2 or (split_at_turns and not _through(node, neighbors))
    }
    used = set()
    ordered = sorted(links, key=lambda node: (node not in stops, _node_key(node)))
    for first in ordered:
        for second in sorted(links[first], key=_node_key):
            if (first, second) in used:
                continue
            chain = [first]
            previous, node = first, second
            while (previous, node) not in used:
                used.update(((previous, node), (node, previous)))
                chain.append(node)
                if node in stops:
                    break
                (following,) = links[node] - {previous}
                previous, node = node, following
            if chain[0] != chain[-1]:
                yield chain


def surface_rail_courses(
    graph, project, *, kind="rail", mode=None, curves=None, source_only=False
):
    chains = surface_rail_chains(graph, kind=kind, mode=mode, source_only=source_only)
    return project_rail_courses(chains, project, curves=curves)


def project_rail_courses(chains, project, *, curves=None):
    for chain in chains:
        lonlat = np.asarray([geography(node.point) for node in chain])
        if curves is not None and len(chain) > 2:
            points = [lonlat[:1]]
            index = 1
            while index < len(chain) - 1:
                turn, count = curves(chain[index - 1 : index + 3])
                points.append(lonlat[index : index + 1] if turn is None else turn)
                index += count
            lonlat = np.concatenate([*points, lonlat[-1:]])
        line = LineString(project(*lonlat.T))
        if not line.is_ring and line.is_simple:
            yield chain, line


def rail_portal_leads(keys, courses, project):
    leads = defaultdict(set)
    for course, _ in courses:
        for nodes in (course, course[::-1]):
            for i, (first, next_node) in enumerate(pairwise(nodes)):
                key = first, next_node.point
                if key in keys:
                    positions = np.asarray(
                        [geography(node.point) for node in nodes[i:]]
                    )
                    leads[key].add(LineString(project(*positions.T)))
    return leads


def rail_tunnel_parts(graph, *, mode="rail"):
    aliases = {join.upper: join.lower for join in graph.rail_layer_joins}
    return (
        (tuple(aliases.get(node, node) for node in path.nodes), path.source[1])
        for path in graph.paths
        if path.attributes.domain[0] == mode and path.attributes.domain[2] == "tunnel"
    )


def tunnel_rail_courses(graph, project, courses, *, mode="rail"):
    portals = defaultdict(set)
    for portal in graph.portals:
        if (
            portal.structure.domain[0] == mode
            and portal.structure.domain[2] == "tunnel"
            and (portal.enter_modes or portal.exit_modes)
        ):
            portals[portal.structure].add((portal.ground, portal.ground_next))
    if not portals:
        return
    leads = rail_portal_leads(set().union(*portals.values()), courses, project)
    parts = []
    memberships = defaultdict(set)
    for nodes, way in rail_tunnel_parts(graph, mode=mode):
        parts.append(nodes)
        for a, b in pairwise(nodes):
            memberships[frozenset((a, b))].add(way)
    chains = trace_rail_chains(parts, split_at_turns=False)
    for nodes, axis in project_rail_courses(chains, project):
        if axis.length <= RAIL_CONTACT_TOLERANCE_M:
            continue
        ends = [
            {line for key in portals.get(node, ()) for line in leads.get(key, ())}
            for node in (nodes[0], nodes[-1])
        ]
        if any(len(end) != 1 for end in ends):
            continue
        approaches = tuple(next(iter(end)) for end in ends)
        ways = {way for edge in pairwise(nodes) for way in memberships[frozenset(edge)]}
        yield axis, approaches, ways


def surface_rail_lines(
    graph, project, *, kind="rail", mode=None, curves=None, source_only=False
):
    for _, line in surface_rail_courses(
        graph, project, kind=kind, mode=mode, curves=curves, source_only=source_only
    ):
        yield line
