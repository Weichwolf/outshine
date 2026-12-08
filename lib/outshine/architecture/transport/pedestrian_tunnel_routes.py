"""Recover covered walking routes and their approaches from graph portals."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.terrain.ground_surface import path_material, path_width

from .route_tiles import geography


@dataclass(frozen=True, slots=True)
class WalkTunnelRoute:
    axis: shapely.LineString
    approaches: tuple[shapely.LineString, shapely.LineString]
    layer: int
    width: float
    material: str
    lit: bool


def walk_tunnel_routes(graph, project):
    portals = {
        item.structure: item
        for item in graph.portals
        if item.structure.domain[2] == "tunnel"
        and "walk" in item.enter_modes
        and "walk" in item.exit_modes
    }
    if not portals:
        return
    branches, bores = defaultdict(dict), defaultdict(dict)
    ends = {(port.ground, port.ground_next) for port in portals.values()}
    position = lambda nodes: project(
        *np.asarray([geography(node.point) for node in nodes]).T
    )
    for path in graph.paths:
        info = path.attributes
        if (
            info.kind != "path"
            or "walk" not in info.modes_in(1)
            or "walk" not in info.modes_in(-1)
        ):
            continue
        tags = dict(info.tags)
        if info.domain[2] == "tunnel":
            if tags.get("subclass") in {"footway", "path"} and tags.get(
                "wheelchair"
            ) not in {1, "yes", "designated"}:
                axis = shapely.normalize(shapely.LineString(position(path.nodes)))
                bores[info.domain][axis] = tags
            continue
        if info.domain[1:] != (0, "", "", False) or tags.get("subclass") == "steps":
            continue
        for nodes in (path.nodes, path.nodes[::-1]):
            for i, (point, peer) in enumerate(pairwise(nodes)):
                key = point, peer.point
                if key in ends:
                    approach = shapely.LineString(position(nodes[i:]))
                    branches[key][approach.wkb] = approach
    contacts = {}
    for node, port in portals.items():
        choices = branches[port.ground, port.ground_next]
        if len(choices) == 1:
            contacts[node.domain, tuple(position((node,))[0])] = next(
                iter(choices.values())
            )
    for domain, lines in bores.items():
        segments = sorted(lines, key=lambda line: line.wkb)
        index = shapely.STRtree(segments)
        merged = shapely.line_merge(shapely.MultiLineString(segments))
        for axis in shapely.get_parts(merged):
            if axis.geom_type != "LineString" or axis.is_closed:
                continue
            start = contacts.get((domain, axis.coords[0]))
            end = contacts.get((domain, axis.coords[-1]))
            if start is not None and end is not None:
                parts = index.geometries[index.query(axis, predicate="covers")]
                if not len(parts):
                    continue
                yield WalkTunnelRoute(
                    axis,
                    (start, end),
                    domain[1] or -1,
                    min(path_width(lines[part]) for part in parts),
                    path_material(lines[max(parts, key=lambda part: part.length)]),
                    all(lines[part].get("lit") != "no" for part in parts),
                )
