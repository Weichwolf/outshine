"""Qualify mapped outdoor approaches to bridges and tunnels."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace

import numpy as np
from shapely import LineString

from outshine.geometry.geodesy import local_metric, metres_at

from .rail_turnouts import ALIGNMENT_ALLOWANCE_M, track_layout
from .route_records import RouteNode
from .route_tiles import THROUGH_TURN_COSINE, geography, opposing_spokes


@dataclass(frozen=True, slots=True)
class RoutePortal:
    ground: RouteNode
    structure: RouteNode
    ground_next: tuple[int, int]
    structure_next: tuple[int, int]
    enter_modes: frozenset[str]
    exit_modes: frozenset[str]
    second_structure_next: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class RouteRailBridgeFork:
    ground: RouteNode
    structure: RouteNode
    ground_spokes: tuple[tuple[int, int], tuple[int, int]]


@dataclass(frozen=True, slots=True)
class RouteRoadBridgeFork:
    ground: RouteNode
    structure: RouteNode
    structure_next: tuple[int, int]
    ground_spokes: tuple[tuple[int, int], tuple[int, int]]
    leaves_bridge: bool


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


@dataclass(frozen=True, slots=True)
class RouteRailLayerJoin:
    lower: RouteNode
    upper: RouteNode
    to_upper: bool
    to_lower: bool


def _structure_end(node):
    _, level, role, floor, indoor = node.domain
    if node.cut is not None or level is None or floor or indoor:
        return False
    return (role == "bridge" and level >= 0) or (role == "tunnel" and level <= 0)


def _public_modes_in(attributes, direction):
    return attributes.modes_in(direction)


def _spokes(paths, ends, modes_in=_public_modes_in):
    spokes = defaultdict(dict)
    points = {node.point for node in ends}
    for path in paths:
        directions = None
        for i, node in enumerate(path.nodes):
            if node.cut is not None or node.point not in points:
                continue
            if node.domain[1:] != (0, "", "", False) and node not in ends:
                continue
            if directions is None:
                directions = modes_in(path.attributes, 1), modes_in(path.attributes, -1)
            forward, backward = directions
            peers = spokes[node]
            if i:
                arrival, departure = peers.setdefault(path.nodes[i - 1].point, (set(), set()))
                arrival.update(forward)
                departure.update(backward)
            if i + 1 < len(path.nodes):
                arrival, departure = peers.setdefault(path.nodes[i + 1].point, (set(), set()))
                arrival.update(backward)
                departure.update(forward)
    return spokes


def _lower_path(path):
    attributes = path.attributes
    mode, layer, role, floor, indoor = attributes.domain
    return (
        attributes.kind == "path"
        and mode == "land"
        and layer is not None
        and layer < 0
        and not (role or floor or indoor)
        and "walk" in attributes.public_modes
        and dict(attributes.tags).get("subclass") in {"footway", "path", "pedestrian"}
    )


def _road_fork(land, structure, structure_next, choices, roads):
    motor = "motor"
    enter = [link.ground_next for link in choices if motor in link.enter_modes]
    leave = [link.ground_next for link in choices if motor in link.exit_modes]
    arms = leave or enter
    if (enter and leave) or len(arms) != 2:
        return None
    arriving = 0 if leave else 1
    evidence = (
        roads[structure].get(structure_next, ((), ()))[arriving],
        *(roads[land].get(peer, ((), ()))[1 - arriving] for peer in arms),
    )
    if any(len(spoke) != 1 for spoke in evidence):
        return None
    ((kind, ramp), *branches) = (next(iter(spoke)) for spoke in evidence)
    if any(
        (ramp and not branch_ramp) or (not ramp and branch_kind != kind)
        for branch_kind, branch_ramp in branches
    ):
        return None
    a, b = sorted(arms)
    return RouteRoadBridgeFork(land, structure, structure_next, (a, b), bool(leave))


def _shared_bridge_mouth(land, structure, ground_spokes, bridge_spokes):
    motor = "motor"
    ground = [
        (point, arrive, leave)
        for point, (arrive, leave) in ground_spokes.items()
        if motor in arrive or motor in leave
    ]
    if len(ground) != 1 or len(bridge_spokes) != 2:
        return None
    ground_next, inbound, outbound = ground[0]
    arms = sorted(bridge_spokes.items())
    if any((motor in arrive) == (motor in leave) for _, (arrive, leave) in arms):
        return None
    flows = [
        (inbound & leave, arrive & outbound)
        for point, (arrive, leave) in arms
        if opposing_spokes(land.point, ground_next, point)
    ]
    if len(flows) != 2:
        return None
    directions = {(motor in enter, motor in exit) for enter, exit in flows}
    if directions not in ({(True, False)}, {(False, True)}):
        return None
    enter, exit = zip(*flows, strict=True)
    return RoutePortal(
        land,
        structure,
        ground_next,
        arms[0][0],
        frozenset().union(*enter),
        frozenset().union(*exit),
        second_structure_next=arms[1][0],
    )


def route_mouths(paths, *, modes_in=_public_modes_in):
    """Link the source topology at clear mouths. Grade and clearance belong to the surface fit."""
    ends = {
        node
        for path in paths
        for node in (path.nodes[0], path.nodes[-1])
        if _structure_end(node) or (node.cut is None and _lower_path(path))
    }
    if not ends:
        return (), (), ()
    spokes = _spokes(paths, ends, modes_in)
    ground = {
        (node.point, node.domain[0]): node
        for node in spokes
        if node.domain[1:] == (0, "", "", False)
    }
    candidates, forks, road_forks = [], defaultdict(list), []
    competing = Counter((node.point, node.domain[0]) for node in ends)
    roads = None

    def one_way(attributes, direction):
        if len(attributes.directions) == 1 and "motor" in modes_in(
            attributes, direction
        ):
            ramp = dict(attributes.tags).get("ramp") in (1, "1", "yes")
            return ((attributes.kind, ramp),)
        return ()

    for structure in sorted(ends, key=lambda node: (node.point, node.domain)):
        approaches = spokes[structure]
        land = ground.get((structure.point, structure.domain[0]))
        if land is None:
            continue
        if len(approaches) == 2 and (
            structure.domain[0] == "land"
            and structure.domain[1] > 0
            and structure.domain[2] == "bridge"
            and competing[structure.point, "land"] == 1
        ):
            mouth = _shared_bridge_mouth(land, structure, spokes[land], approaches)
            if mouth is not None:
                candidates.append(mouth)
        if len(approaches) != 1:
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
        elif (
            structure.domain[0] == "rail"
            and structure.domain[1] > 0
            and structure.domain[2] == "bridge"
            and len(choices) == len(spokes[land]) == 2
            and all("rail" in link.enter_modes & link.exit_modes for link in choices)
        ):
            a, b = sorted(link.ground_next for link in choices)
            forks[land].append(RouteRailBridgeFork(land, structure, (a, b)))
        elif (
            structure.domain[0] == "land"
            and structure.domain[1] > 0
            and structure.domain[2] == "bridge"
            and competing[structure.point, "land"] == 1
            and sum("motor" in a or "motor" in b for a, b in spokes[land].values()) == 2
        ):
            if roads is None:
                roads = _spokes(paths, ends, one_way)
            fork = _road_fork(land, structure, structure_next, choices, roads)
            if fork is not None:
                road_forks.append(fork)
    counts = Counter(portal.ground for portal in candidates)
    portals = tuple(portal for portal in candidates if counts[portal.ground] == 1)
    switches = tuple(
        choices[0]
        for node, choices in forks.items()
        if len(choices) == 1 and not counts[node]
    )
    return portals, switches, tuple(road_forks)


def route_portals(paths, *, modes_in=_public_modes_in):
    return route_mouths(paths, modes_in=modes_in)[0]


def _one_way_branch_keeps_through_route(
    point, far, upper_flow, approaches, directions, mode
):
    if upper_flow[0] == upper_flow[1]:
        return False
    flows = {(mode in arrive, mode in leave) for arrive, leave in approaches.values()}
    eligible = [joint for joint in directions if joint.to_upper or joint.to_lower]
    if len(eligible) != 1 or flows != {(True, False), (False, True)}:
        return False
    (branch,) = eligible
    stock = next(near for near in approaches if near != branch.lower_next)
    return all(
        opposing_spokes(
            point, branch.lower_next, peer, minimum_opposition=THROUGH_TURN_COSINE
        )
        for peer in (far, stock)
    )


def route_bridge_joints(paths, *, mode="motor"):
    ends = {
        node
        for path in paths
        if path.attributes.domain[0] == "land"
        and path.attributes.domain[2] == "bridge"
        and mode in path.attributes.public_modes
        and (mode == "motor" or path.attributes.kind == "path")
        for node in (path.nodes[0], path.nodes[-1])
        if _structure_end(node)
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
        approaches = spokes[lower]
        upper_arms = spokes[upper]
        if mode == "motor" and len(approaches) == 1 and len(upper_arms) == 2:
            ((near, (arrive, leave)),) = approaches.items()
            into, out = mode in arrive, mode in leave
            if into != out and all(
                (mode in inbound, mode in outbound) == (out, into)
                and opposing_spokes(
                    point, near, far, minimum_opposition=THROUGH_TURN_COSINE
                )
                for far, (inbound, outbound) in upper_arms.items()
            ):
                joints.append(RouteBridgeJoint(lower, upper, near, into, out))
            continue
        split = mode == "motor" and len(approaches) == 2
        if len(upper_arms) != 1 or (len(approaches) != 1 and not split):
            continue
        ((far, (upper_arrive, upper_leave)),) = upper_arms.items()
        directions = [
            RouteBridgeJoint(
                lower,
                upper,
                near,
                mode in arrive & upper_leave,
                mode in upper_arrive & leave,
            )
            for near, (arrive, leave) in approaches.items()
            if opposing_spokes(point, near, far)
        ]
        if split:
            separate_directions = {(j.to_upper, j.to_lower) for j in directions} == {
                (True, False),
                (False, True),
            }
            upper_flow = mode in upper_arrive, mode in upper_leave
            one_way = (
                len(directions) == 2
                and upper_flow[0] != upper_flow[1]
                and {
                    (mode in arrive, mode in leave)
                    for arrive, leave in approaches.values()
                }
                == {upper_flow[::-1]}
                and all(
                    opposing_spokes(
                        point, near, far, minimum_opposition=THROUGH_TURN_COSINE
                    )
                    for near in approaches
                )
            )
            if not (
                separate_directions
                or one_way
                or _one_way_branch_keeps_through_route(
                    point, far, upper_flow, approaches, directions, mode
                )
            ):
                continue
        joints.extend(j for j in directions if j.to_upper or j.to_lower)
    return tuple(joints)


def shared_bridge_approaches(paths):
    """Recover an explicitly layered shared path between a bridge end and ground."""
    bridge_ends = {
        node.point
        for path in paths
        if path.attributes.kind == "path"
        and {"walk", "bicycle"} <= path.attributes.public_modes
        for node in (path.nodes[0], path.nodes[-1])
        if node.domain[2] == "bridge" and _structure_end(node)
    }
    if not bridge_ends:
        return paths
    relays = {}
    for i, path in enumerate(paths):
        attributes = path.attributes
        mode, level, role, floor, indoor = attributes.domain
        if (
            (mode, role, floor, indoor) != ("land", "", "", False)
            or not level
            or level < 0
            or attributes.kind != "path"
            or not {"walk", "bicycle"} <= attributes.public_modes
            or dict(attributes.tags).get("subclass") == "steps"
        ):
            continue
        ends = path.nodes[0], path.nodes[-1]
        if (
            any(n.cut is not None for n in ends)
            or sum(n.point in bridge_ends for n in ends) != 1
        ):
            continue
        domain = ("land", level, "bridge", "", False)
        relays[i] = replace(
            path,
            attributes=replace(attributes, domain=domain),
            nodes=tuple(replace(node, domain=domain) for node in path.nodes),
        )
    if not relays:
        return paths
    candidates = [relays.get(i, path) for i, path in enumerate(paths)]
    ports = {p.structure: p for p in route_portals(candidates)}
    walking = {
        (joint.lower, joint.upper): joint
        for joint in route_bridge_joints(candidates, mode="walk")
    }
    relay_nodes = {n for path in relays.values() for n in path.nodes}
    joints = {
        joint.lower: (joint, walking[joint.lower, joint.upper])
        for joint in route_bridge_joints(candidates, mode="bicycle")
        if joint.upper not in relay_nodes
        and joint.upper.domain[1] == joint.lower.domain[1] + 1
        and (joint.lower, joint.upper) in walking
    }
    result = list(paths)
    for i, path in relays.items():
        a, b = path.nodes[0], path.nodes[-1]
        near, far = (b, a) if a.point in bridge_ends else (a, b)
        if near not in ports or far not in joints:
            continue
        portal = ports[near]
        bike, walk = joints[far]
        modes = {"walk", "bicycle"}
        if (
            modes <= portal.enter_modes
            and bike.to_upper
            and walk.to_upper
            or modes <= portal.exit_modes
            and bike.to_lower
            and walk.to_lower
        ):
            result[i] = path
    return result


def _gauges(path):
    gauge = str(dict(path.attributes.tags).get("gauge", ""))
    return {value.strip() for value in gauge.split(";") if value.strip().isdecimal()}


def is_rail_cut(domain):
    mode, level, structure, floor, indoor = domain
    return (
        mode == "rail"
        and level is not None
        and level < 0
        and not (structure or floor or indoor)
    )


def route_rail_cut_links(paths):
    tracks = [path for path in paths if path.attributes.domain[0] == "rail"]
    cut_ends = {
        node
        for path in tracks
        if is_rail_cut(path.attributes.domain)
        for node in (path.nodes[0], path.nodes[-1])
        if node.cut is None
    }
    if not cut_ends:
        return ()
    points = {node.point for node in cut_ends}
    ends = cut_ends | {
        node
        for path in tracks
        for node in (path.nodes[0], path.nodes[-1])
        if node.point in points and _structure_end(node) and node.domain[2] == "tunnel"
    }
    spokes = _spokes(tracks, ends)
    by_point = defaultdict(list)
    for node, neighbours in spokes.items():
        if neighbours:
            by_point[node.point].append(node)
    gauges = defaultdict(set)
    for path in tracks:
        known = _gauges(path)
        if known:
            for node in path.nodes:
                if node.point in points:
                    gauges[node].update(known)
    result = []
    for point, nodes in sorted(by_point.items()):
        if len(nodes) != 2 or sum(node in cut_ends for node in nodes) != 1:
            continue
        cut, peer = sorted(nodes, key=lambda node: node not in cut_ends)
        if len(spokes[cut]) != 1 or (
            gauges[cut] and gauges[peer] and gauges[cut].isdisjoint(gauges[peer])
        ):
            continue
        ground, structure = (cut, peer) if peer.domain[2] == "tunnel" else (peer, cut)
        if structure == peer and len(spokes[peer]) != 1:
            continue
        choices = []
        for left, (incoming, outgoing) in spokes[ground].items():
            for right, (arriving, leaving) in spokes[structure].items():
                enter, leave = incoming & leaving, arriving & outgoing
                if (enter or leave) and opposing_spokes(point, left, right):
                    choices.append(
                        RoutePortal(
                            ground,
                            structure,
                            left,
                            right,
                            frozenset(enter),
                            frozenset(leave),
                        )
                    )
        if len(choices) == 1:
            result.extend(choices)
    return tuple(result)


def _layer_turnout_stem(branch, through, spokes):
    origin = branch.point
    (approach,) = spokes[branch]
    peers = tuple(spokes[through])
    opposite = [peer for peer in peers if opposing_spokes(origin, peer, approach)]
    if len(opposite) != 1 or not opposing_spokes(origin, *peers):
        return None
    directions = (approach, *peers)
    longitude, latitude = np.asarray([geography(point) for point in directions]).T
    pivot = geography(origin)
    ends = local_metric(longitude, latitude, pivot, metres_at(pivot[1]))
    layout = track_layout(
        (
            ((through, replace(through, point=peer)), LineString([(0, 0), end]))
            for peer, end in zip(directions, ends, strict=True)
        ),
        ALIGNMENT_ALLOWANCE_M,
    )
    return opposite[0] if len(layout.turnouts) == 1 else None


def route_rail_layer_joins(paths, portals):
    tunnel_paths = [
        path
        for path in paths
        if path.attributes.domain[0] == "rail" and path.attributes.domain[2] == "tunnel"
    ]
    occupied = {p.structure.point for p in portals if p.structure.domain[0] == "rail"}
    terminals = {
        node
        for path in tunnel_paths
        for node in (path.nodes[0], path.nodes[-1])
        if _structure_end(node) and node.point not in occupied
    }
    points = {node.point for node in terminals}
    if not points:
        return ()
    sites, gauges, interior = defaultdict(set), defaultdict(set), set()
    for path in tunnel_paths:
        known = _gauges(path)
        last = len(path.nodes) - 1
        for i, node in enumerate(path.nodes):
            if node.point not in points or not _structure_end(node):
                continue
            sites[node.point].add(node)
            gauges[node].update(known)
            if 0 < i < last:
                interior.add(node)
    pairs = [
        sorted(nodes, key=lambda node: node.domain[1])
        for _, nodes in sorted(sites.items())
        if len(nodes) == 2 and len({node.domain[1] for node in nodes}) == 2
    ]
    if not pairs:
        return ()
    spokes = _spokes(tunnel_paths, {n for pair in pairs for n in pair})
    result = []
    for lower, upper in pairs:
        if gauges[lower] and gauges[upper] and gauges[lower].isdisjoint(gauges[upper]):
            continue
        endpoints = (lower, upper)
        degrees = tuple(len(spokes[node]) for node in endpoints)
        if degrees == (1, 1) and all(node not in interior for node in endpoints):
            a, b = (next(iter(spokes[node])) for node in endpoints)
            if not opposing_spokes(lower.point, a, b):
                continue
        elif sorted(degrees) == [1, 2]:
            branch, through = endpoints if degrees[0] == 1 else endpoints[::-1]
            if branch not in terminals or branch in interior or through not in interior:
                continue
            stem = _layer_turnout_stem(branch, through, spokes)
            if stem is None:
                continue
            pair = (next(iter(spokes[branch])), stem)
            a, b = pair if branch == lower else pair[::-1]
        else:
            continue
        arrive_lower, leave_lower = spokes[lower][a]
        arrive_upper, leave_upper = spokes[upper][b]
        to_upper = "rail" in arrive_lower & leave_upper
        to_lower = "rail" in arrive_upper & leave_lower
        if to_upper or to_lower:
            result.append(RouteRailLayerJoin(lower, upper, to_upper, to_lower))
    return tuple(result)


def route_rail_tunnel_joints(paths):
    gauges = defaultdict(set)
    for path in paths:
        mode = path.attributes.domain[0]
        if mode not in path.attributes.public_modes or not (
            path.attributes.kind == "rail" or mode in {"subway", "light_rail", "tram"}
        ):
            continue
        known = _gauges(path)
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
