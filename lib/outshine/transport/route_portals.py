"""Qualify mapped outdoor approaches to bridges and tunnels."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .route_tiles import opposing_spokes

if TYPE_CHECKING:
    from .route_graph import RouteNode


@dataclass(frozen=True, slots=True)
class RoutePortal:
    ground: RouteNode
    structure: RouteNode
    ground_next: tuple[int, int]
    structure_next: tuple[int, int]
    enter_modes: frozenset[str]
    exit_modes: frozenset[str]


@dataclass(frozen=True, slots=True)
class RouteBridgeJoint:
    lower: RouteNode
    upper: RouteNode
    lower_next: tuple[int, int]
    to_upper: bool
    to_lower: bool


@dataclass(frozen=True, slots=True)
class RouteRailTunnelJoint:
    bridge: RouteNode
    tunnel: RouteNode
    bridge_next: tuple[int, int]
    tunnel_next: tuple[int, int]
    enter_modes: frozenset[str]
    exit_modes: frozenset[str]


def _structure_end(node):
    _, level, role, floor, indoor = node.domain
    if node.cut is not None or level is None or floor or indoor:
        return False
    return (role == "bridge" and level >= 0) or (role == "tunnel" and level <= 0)


def _spokes(paths, ends):
    spokes = defaultdict(dict)
    points = {node.point for node in ends}
    for path in paths:
        forward = path.attributes.modes_in(1)
        backward = path.attributes.modes_in(-1)
        for a, b in zip(path.nodes[:-1], path.nodes[1:], strict=True):
            for node, peer, incoming, outgoing in (
                (a, b, backward, forward),
                (b, a, forward, backward),
            ):
                if node.cut is not None or node.point not in points:
                    continue
                if node.domain[1:] != (0, "", "", False) and node not in ends:
                    continue
                arrival, departure = spokes[node].setdefault(peer.point, (set(), set()))
                arrival.update(incoming)
                departure.update(outgoing)
    return spokes


def _lower_path(path):
    attributes = path.attributes
    return (
        attributes.kind == "path"
        and attributes.domain == ("land", -1, "", "", False)
        and "walk" in attributes.public_modes
        and dict(attributes.tags).get("subclass") in {"footway", "path", "pedestrian"}
    )


def route_portals(paths):
    """Link the source topology at clear mouths. Grade and clearance belong to the surface fit."""
    ends = {
        node
        for path in paths
        for node in (path.nodes[0], path.nodes[-1])
        if _structure_end(node) or (node.cut is None and _lower_path(path))
    }
    if not ends:
        return ()
    spokes = _spokes(paths, ends)
    ground = {
        (node.point, node.domain[0]): node
        for node in spokes
        if node.domain[1:] == (0, "", "", False)
    }
    candidates = []
    for structure in sorted(ends, key=lambda node: (node.point, node.domain)):
        approaches = spokes[structure]
        land = ground.get((structure.point, structure.domain[0]))
        if land is None or len(approaches) != 1:
            continue
        ((structure_next, (arrive, depart)),) = approaches.items()
        choices = []
        for ground_next, (incoming, outgoing) in spokes[land].items():
            enter, leave = incoming & depart, arrive & outgoing
            if (enter or leave) and opposing_spokes(
                land.point, ground_next, structure_next
            ):
                choices.append(
                    RoutePortal(
                        land,
                        structure,
                        ground_next,
                        structure_next,
                        frozenset(enter),
                        frozenset(leave),
                    )
                )
        if len(choices) == 1:
            candidates.extend(choices)
    counts = Counter(portal.ground for portal in candidates)
    return tuple(portal for portal in candidates if counts[portal.ground] == 1)


def route_bridge_joints(paths, *, mode="motor"):
    ends = {
        node
        for path in paths
        if path.attributes.domain[0] == "land"
        and path.attributes.domain[2] == "bridge"
        and mode in path.attributes.public_modes
        and (mode == "motor" or path.attributes.kind == "path")
        for node in (path.nodes[0], path.nodes[-1])
        if _structure_end(node) and node.domain[1] > 0
    }
    if not ends:
        return ()
    by_point = defaultdict(list)
    for node in sorted(ends, key=lambda node: (node.point, node.domain[1])):
        by_point[node.point].append(node)
    spokes = _spokes(paths, ends)
    surface = {
        node.point for node in spokes if node.domain == ("land", 0, "", "", False)
    }
    joints = []
    for point, nodes in by_point.items():
        if len(nodes) != 2 or point in surface:
            continue
        lower, upper = nodes
        if len(spokes[lower]) != 1 or len(spokes[upper]) != 1:
            continue
        ((near, (lower_arrive, lower_leave)),) = spokes[lower].items()
        ((far, (upper_arrive, upper_leave)),) = spokes[upper].items()
        if not opposing_spokes(point, near, far):
            continue
        to_upper = mode in lower_arrive & upper_leave
        to_lower = mode in upper_arrive & lower_leave
        if to_upper or to_lower:
            joints.append(RouteBridgeJoint(lower, upper, near, to_upper, to_lower))
    return tuple(joints)


def route_rail_tunnel_joints(paths):
    gauges = defaultdict(set)
    for path in paths:
        mode = path.attributes.domain[0]
        if mode not in path.attributes.public_modes or not (
            path.attributes.kind == "rail" or mode in {"subway", "light_rail", "tram"}
        ):
            continue
        gauge = str(dict(path.attributes.tags).get("gauge", ""))
        known = {
            value.strip() for value in gauge.split(";") if value.strip().isdecimal()
        }
        for node in (path.nodes[0], path.nodes[-1]):
            if _structure_end(node):
                gauges[node].update(known)
    sites = defaultdict(list)
    for node in gauges:
        sites[node.domain[0], node.point].append(node)
    pairs = [
        sorted(nodes, key=lambda node: node.domain[2])
        for _, nodes in sorted(sites.items())
        if len(nodes) == 2
        and {node.domain[2] for node in nodes} == {"bridge", "tunnel"}
    ]
    if not pairs:
        return ()
    spokes = _spokes(paths, {node for pair in pairs for node in pair})
    ground = {
        (node.domain[0], node.point)
        for node in spokes
        if node.domain[1:] == (0, "", "", False)
    }
    result = []
    for bridge, tunnel in pairs:
        point = bridge.point
        if (bridge.domain[0], point) in ground:
            continue
        if len(spokes[bridge]) != 1 or len(spokes[tunnel]) != 1:
            continue
        if (
            gauges[bridge]
            and gauges[tunnel]
            and gauges[bridge].isdisjoint(gauges[tunnel])
        ):
            continue
        ((bridge_next, (bridge_arrive, bridge_leave)),) = spokes[bridge].items()
        ((tunnel_next, (tunnel_arrive, tunnel_leave)),) = spokes[tunnel].items()
        if not opposing_spokes(point, bridge_next, tunnel_next):
            continue
        enter = bridge_arrive & tunnel_leave
        leave = tunnel_arrive & bridge_leave
        if enter or leave:
            result.append(
                RouteRailTunnelJoint(
                    bridge,
                    tunnel,
                    bridge_next,
                    tunnel_next,
                    frozenset(enter),
                    frozenset(leave),
                )
            )
    return tuple(result)
