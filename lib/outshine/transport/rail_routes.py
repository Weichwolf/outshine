"""Trace ground rail chains through proven graph nodes and tile joins."""

from collections import defaultdict
from itertools import pairwise

import numpy as np
from shapely import LineString

from .route_tiles import geography, opposing_spokes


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


def ground_rail_extensions(graph, project):
    paths = tuple(_ground_paths(graph, "rail", "rail", False))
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


def trace_rail_chains(paths):
    links = defaultdict(set)
    for nodes in paths:
        for a, b in pairwise(nodes):
            links[a].add(b)
            links[b].add(a)
    stops = {node for node, neighbors in links.items() if not _through(node, neighbors)}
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
            for index, (before, middle, after) in enumerate(
                zip(chain, chain[1:], chain[2:]), start=1
            ):
                turn = curves(before, middle, after)
                points.append(lonlat[index : index + 1] if turn is None else turn)
            lonlat = np.concatenate([*points, lonlat[-1:]])
        line = LineString(project(*lonlat.T))
        if not line.is_ring and line.is_simple:
            yield chain, line


def surface_rail_lines(
    graph, project, *, kind="rail", mode=None, curves=None, source_only=False
):
    for _, line in surface_rail_courses(
        graph, project, kind=kind, mode=mode, curves=curves, source_only=source_only
    ):
        yield line
