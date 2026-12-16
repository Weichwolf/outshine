"""Trace mapped rail cuttings and their directional contacts."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING

from shapely import Geometry, LineString

from .rail_routes import project_rail_courses, trace_rail_chains
from .route_portals import RoutePortal, is_rail_cut

if TYPE_CHECKING:
    from .route_records import RouteNode


@dataclass(frozen=True, slots=True)
class RailCuttingSite:
    axis: LineString
    nodes: tuple[RouteNode, ...]
    ports: tuple[RoutePortal | None, RoutePortal | None]
    sources: tuple[frozenset[tuple[tuple[int, int, int], int]], ...]

    @property
    def layer(self) -> int:
        return self.nodes[0].domain[1]


@dataclass(frozen=True, slots=True)
class RailCuttingFloor:
    site: RailCuttingSite
    footprint: Geometry


def rail_cutting_sites(graph, project):
    contacts = defaultdict(list)
    for port in graph.rail_cut_links:
        if is_rail_cut(port.structure.domain):
            contacts[port.structure, port.structure_next].append(port)
        elif is_rail_cut(port.ground.domain):
            contacts[port.ground, port.ground_next].append(port)

    parts = []
    sources = defaultdict(set)
    for path in graph.paths:
        if is_rail_cut(path.attributes.domain):
            parts.append(path.nodes)
            for a, b in pairwise(path.nodes):
                sources[frozenset((a, b))].add(path.source)

    def contact(node, neighbor):
        matches = contacts.get((node, neighbor.point), ())
        return matches[0] if len(matches) == 1 and node.cut is None else None

    for nodes, axis in project_rail_courses(
        trace_rail_chains(parts, split_at_turns=False), project
    ):
        yield RailCuttingSite(
            axis,
            tuple(nodes),
            (contact(nodes[0], nodes[1]), contact(nodes[-1], nodes[-2])),
            tuple(frozenset(sources[frozenset(edge)]) for edge in pairwise(nodes)),
        )
