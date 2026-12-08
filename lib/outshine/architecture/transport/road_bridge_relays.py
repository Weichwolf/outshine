"""Qualify mapped layered roads between a bridge and a ground or tunnel approach."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING

from .route_portals import _spokes, _structure_end
from .route_tiles import opposing_spokes

if TYPE_CHECKING:
    from .route_graph import RouteNode


@dataclass(frozen=True, slots=True)
class RoadBridgeRelay:
    bridge: RouteNode
    course: tuple[RouteNode, ...]
    terminal: RouteNode
    tags: tuple
    inbound: frozenset[str]
    outbound: frozenset[str]
    ground_next: tuple[int, int] | None = None

    def connections(self, mode):
        if mode in self.inbound:
            yield self.terminal, self.course[-1]
            yield self.course[0], self.bridge
        if mode in self.outbound:
            yield self.bridge, self.course[0]
            yield self.course[-1], self.terminal


def _layered_roads(paths):
    graph = defaultdict(dict)
    for path in paths:
        attributes = path.attributes
        family, layer, structure, floor, indoor = attributes.domain
        if (
            layer is None
            or layer == 0
            or (family, structure, floor, indoor) != ("land", "", "", False)
        ):
            continue
        forward, reverse = attributes.modes_in(1), attributes.modes_in(-1)
        tags = attributes.tags
        for a, b in pairwise(path.nodes):
            graph[a].setdefault(b, set()).add((tags, forward, reverse))
            graph[b].setdefault(a, set()).add((tags, reverse, forward))
    return graph


def _follow_layered_road(graph, start):
    course = [start]
    visited = {start}
    current, previous = start, None
    tags = None
    outgoing, incoming = None, None
    while options := [node for node in graph[current] if node != previous]:
        if len(options) != 1:
            return None
        (next_node,) = options
        if next_node in visited or len(graph[current][next_node]) != 1:
            return None
        ((observed, forward, reverse),) = graph[current][next_node]
        if tags is not None and observed != tags:
            return None
        tags = observed
        outgoing = forward if outgoing is None else outgoing & forward
        incoming = reverse if incoming is None else incoming & reverse
        if "motor" not in outgoing | incoming:
            return None
        visited.add(next_node)
        course.append(next_node)
        previous, current = current, next_node
    return tuple(course), tags, incoming, outgoing


def road_bridge_relays(paths):
    roads = tuple(path for path in paths if "motor" in path.attributes.public_modes)
    graph = _layered_roads(roads)
    tips = {
        node for node, peers in graph.items() if node.cut is None and len(peers) == 1
    }
    if not tips:
        return ()
    positions = {node.point for node in tips}
    bridge_ends = {
        node
        for path in roads
        for node in (path.nodes[0], path.nodes[-1])
        if node.cut is None and node.domain[2] == "bridge" and node.point in positions
    }
    deck = {(node.point, node.domain[1]): node for node in bridge_ends}
    decks_at_point = defaultdict(list)
    for node in bridge_ends:
        decks_at_point[node.point].append(node)
    tunnels_at_point = defaultdict(set)
    for path in roads:
        for node in (path.nodes[0], path.nodes[-1]):
            if (
                node.point in positions
                and node.domain[2] == "tunnel"
                and _structure_end(node)
            ):
                tunnels_at_point[node.point].add(node)
    tunnel_ends = {node for nodes in tunnels_at_point.values() for node in nodes}
    spokes = _spokes(roads, tips | bridge_ends | tunnel_ends)
    ground = {
        node.point: node for node in spokes if node.domain == ("land", 0, "", "", False)
    }
    relays = []
    for start in sorted(tips, key=lambda node: (node.point, node.domain)):
        level = start.domain[1]
        if level < 0:
            candidates = decks_at_point.get(start.point, ())
            if len(candidates) != 1 or candidates[0].domain[1] <= 0:
                continue
            (bridge,) = candidates
        else:
            bridge = deck.get((start.point, level))
        if bridge is None or len(spokes[bridge]) != 1 or start.point in ground:
            continue
        traced = _follow_layered_road(graph, start)
        if traced is None:
            continue
        course, tags, incoming, outgoing = traced
        end = course[-1]
        land = ground.get(end.point)
        competing_deck = (
            end.point in decks_at_point
            if level < 0
            else (end.point, end.domain[1]) in deck
        )
        if end.cut is not None or competing_deck:
            continue
        tunnels = tunnels_at_point.get(end.point, ())
        if land is not None:
            terminal = land
        elif (
            len(tunnels) == 1
            and end.point not in decks_at_point
            and start.point not in tunnels_at_point
        ):
            (terminal,) = tunnels
            if len(spokes[terminal]) != 1:
                continue
        else:
            continue
        ((bridge_next, (arrive, depart)),) = spokes[bridge].items()
        if not opposing_spokes(start.point, course[1].point, bridge_next):
            continue
        into, out = set(), set()
        motor_receivers = []
        for peer, (terminal_arrive, terminal_depart) in spokes[terminal].items():
            if opposing_spokes(end.point, course[-2].point, peer):
                entry = terminal_arrive & incoming & depart
                exit = terminal_depart & outgoing & arrive
                into.update(entry)
                out.update(exit)
                if "motor" in entry | exit:
                    motor_receivers.append(peer)
        if motor_receivers and (level > 0 or len(motor_receivers) == 1):
            relays.append(
                RoadBridgeRelay(
                    bridge,
                    course,
                    terminal,
                    tags,
                    frozenset(into),
                    frozenset(out),
                    ground_next=motor_receivers[0]
                    if land is not None and level < 0
                    else None,
                )
            )

    def unique_terminal(relay):
        return relay.ground_next is not None or relay.terminal.domain[2] == "tunnel"

    receiving = Counter(relay.terminal for relay in relays if unique_terminal(relay))
    bridges = Counter(relay.bridge for relay in relays)
    return tuple(
        relay
        for relay in relays
        if (not unique_terminal(relay) or receiving[relay.terminal] == 1)
        and (relay.terminal.domain[2] != "tunnel" or bridges[relay.bridge] == 1)
    )
