"""Build attributed route incidence from original vertices and resolved tile seams."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from itertools import chain

from .rail_route_contacts import RailGeometry, recover_rail_geometry
from .road_bridge_contacts import RoadBridgeGeometry, recover_road_bridge_joins
from .road_bridge_relays import RoadBridgeRelay, road_bridge_relays
from .route_class import NON_PUBLIC, route_class, route_directions, route_storey
from .route_portals import (
    RouteBridgeJoint,
    RoutePortal,
    RouteRailBridgeFork,
    RouteRailLayerJoin,
    RouteRailTunnelJoint,
    RouteRoadBridgeFork,
    route_bridge_joints,
    route_mouths,
    route_portals,
    route_rail_cut_links,
    route_rail_layer_joins,
    route_rail_tunnel_joints,
    shared_bridge_approaches,
)
from .route_records import (
    RouteAttributes,
    RouteContact,
    RouteFrontier,
    RouteNode,
    RoutePath,
)
from .route_seams import match_seams
from .route_tiles import WORLD_CELLS, RouteTile, ordered_fragments

ROADS = {
    "motorway",
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "minor",
    "service",
    "track",
    "busway",
    "bus_guideway",
    "raceway",
}
RAILS = {"rail", "transit"}


@dataclass(frozen=True, slots=True)
class RouteGraph:
    paths: tuple[RoutePath, ...]
    contacts: tuple[RouteContact, ...]
    frontiers: tuple[RouteFrontier, ...]
    seam_pairs: tuple[tuple[int, int], ...]
    portals: tuple[RoutePortal, ...]
    rail_geometry: RailGeometry | None = None
    deck_rail_geometry: RailGeometry | None = None
    bridge_joints: tuple[RouteBridgeJoint, ...] = ()
    road_bridge_geometry: RoadBridgeGeometry | None = None
    rail_tunnel_joints: tuple[RouteRailTunnelJoint, ...] = ()
    rail_bridge_forks: tuple[RouteRailBridgeFork, ...] = ()
    rail_layer_joins: tuple[RouteRailLayerJoin, ...] = ()
    rail_cut_links: tuple[RoutePortal, ...] = ()
    road_bridge_forks: tuple[RouteRoadBridgeFork, ...] = ()
    road_bridge_relays: tuple[RoadBridgeRelay, ...] = ()
    road_tunnel_relays: tuple[RoadBridgeRelay, ...] = ()

    @property
    def rail_paths(self):
        return self.paths if self.rail_geometry is None else self.rail_geometry.paths

    @property
    def bridge_road_paths(self):
        geometry = self.road_bridge_geometry
        return self.paths if geometry is None else geometry.paths

    @property
    def bridge_road_portals(self):
        geometry = self.road_bridge_geometry
        return self.portals if geometry is None else route_portals(geometry.paths)

    def bridge_transitions(self, mode):
        if mode == "motor":
            return self.bridge_joints
        if mode in {"walk", "bicycle"}:
            return route_bridge_joints(self.paths, mode=mode)
        return ()

    def connections(self, mode):
        """Yield directed source links. Structures still require a feasible height fit."""
        emitted = set()
        paths = self.bridge_road_paths if mode == "motor" else self.paths
        for path in paths:
            _, _, _, floor, indoor = path.attributes.domain
            if mode not in path.attributes.public_modes or (indoor and not floor):
                continue
            directions = [d for d in (1, -1) if mode in path.attributes.modes_in(d)]
            for a, b in zip(path.nodes[:-1], path.nodes[1:], strict=True):
                for direction in directions:
                    edge = (a, b) if direction > 0 else (b, a)
                    if edge not in emitted:
                        emitted.add(edge)
                        yield edge
        for portal in self.portals:
            if mode in portal.enter_modes:
                yield portal.ground, portal.structure
            if mode in portal.exit_modes:
                yield portal.structure, portal.ground
        for relay in chain(self.road_bridge_relays, self.road_tunnel_relays):
            yield from relay.connections(mode)
        if mode == "motor":
            for fork in self.road_bridge_forks:
                if fork.leaves_bridge:
                    yield fork.structure, fork.ground
                else:
                    yield fork.ground, fork.structure
        if mode == "rail":
            for link in self.rail_cut_links:
                if mode in link.enter_modes:
                    yield link.ground, link.structure
                if mode in link.exit_modes:
                    yield link.structure, link.ground
            for fork in self.rail_bridge_forks:
                yield fork.ground, fork.structure
                yield fork.structure, fork.ground
            for join in self.rail_layer_joins:
                if join.to_upper:
                    yield join.lower, join.upper
                if join.to_lower:
                    yield join.upper, join.lower
        for joint in self.bridge_transitions(mode):
            for edge, allowed in (
                ((joint.lower, joint.upper), joint.to_upper),
                ((joint.upper, joint.lower), joint.to_lower),
            ):
                if allowed and edge not in emitted:
                    emitted.add(edge)
                    yield edge
        for joint in self.rail_tunnel_joints:
            if mode in joint.enter_modes:
                yield joint.bridge, joint.tunnel
            if mode in joint.exit_modes:
                yield joint.tunnel, joint.bridge


def _mode_defaults(kind, subclass):
    if kind in ROADS:
        if kind in {"motorway", "raceway"}:
            return {"motor"}
        if kind in {"busway", "bus_guideway"}:
            return {"bus"}
        return {"motor", "walk", "bicycle"}
    if kind == "path":
        if subclass == "cycleway":
            return {"bicycle"}
        if subclass == "bridleway":
            return {"horse"}
        return {"walk", "bicycle"} if subclass in {"path", ""} else {"walk"}
    if kind in RAILS:
        return {subclass or "rail"}
    return {"lift"} if kind == "aerialway" else {"ferry"} if kind == "ferry" else set()


def _attributes(tags):
    properties = dict(tags)
    raw_kind = str(properties.get("class", ""))
    kind = route_class(properties)
    subclass = str(properties.get("subclass", ""))
    if kind in ROADS or kind == "path":
        mode = "land"
    elif kind in RAILS:
        mode = subclass or "rail"
    else:
        mode = raw_kind
    structure = properties.get("brunnel", "")
    brunnel = structure if structure in {"bridge", "tunnel"} else ""
    floor, indoor = route_storey(properties)
    raw_layer = str(properties.get("layer", 0))
    level = int(raw_layer) if raw_layer.removeprefix("-").isdecimal() else None
    domain = mode, level, brunnel, floor, indoor
    directions = route_directions(properties)

    modes = _mode_defaults(kind, subclass)
    if properties.get("access") in NON_PUBLIC:
        modes.clear()
    if mode == "land" and properties.get("motor_vehicle") in NON_PUBLIC:
        modes.difference_update(("motor", "bus"))
    for access, mode in (
        (properties.get("foot"), "walk"),
        (properties.get("bicycle"), "bicycle"),
        (properties.get("horse"), "horse"),
        (properties.get("bus", properties.get("psv")), "bus"),
    ):
        if access in NON_PUBLIC:
            modes.discard(mode)
        if (
            access in {"yes", "designated", "permissive", "official"}
            and domain[0] == "land"
        ):
            modes.add(mode)
    if level is None or raw_kind != kind:
        modes.clear()
    return RouteAttributes(raw_kind, domain, directions, frozenset(modes), tags)


def _endpoint_key(fragments, path, index):
    fragment = fragments[path]
    inside = fragment.vertices[1 if index == 0 else -2]
    return fragment.tile, fragment.feature, fragment.vertices[index].point, inside.point


def _node(fragments, path, index, domain, seams):
    vertices = fragments[path].vertices
    vertex = vertices[index]
    point, key = vertex.point, None
    # Seam matches can move only the first and last point of a fragment.
    if not vertex.observed or index == 0 or index == len(vertices) - 1:
        endpoint = -1 if index == len(vertices) - 1 else index
        match = seams.get((path, endpoint))
        if match is not None:
            point, paired, _ = match
            if paired is not None:
                key = _endpoint_key(fragments, *paired)
        elif not vertex.observed:
            key = _endpoint_key(fragments, path, endpoint)
    if not 0 <= point[0] < WORLD_CELLS:
        point = point[0] % WORLD_CELLS, point[1]
    return RouteNode(point, domain, key)


def _surface_neighbours(paths, kinds, points=None):
    incidence = defaultdict(set)
    for path in paths:
        if path.attributes.kind not in kinds or path.attributes.domain[1:] != (0, "", "", False):
            continue
        for i, node in enumerate(path.nodes):
            if node.cut is not None or (points is not None and node.point not in points):
                continue
            adjacent = incidence[node]
            if i:
                adjacent.add(path.nodes[i - 1].point)
            if i + 1 < len(path.nodes):
                adjacent.add(path.nodes[i + 1].point)
    return incidence


def _level_crossings(paths):
    # A crossing needs two distinct rail neighbours in the same domain.
    # Only these locations can require road incidence, even on split ways.
    railway = _surface_neighbours(paths, RAILS)
    points = {node.point for node, peers in railway.items() if len(peers) >= 2}
    if not points:
        return ()
    roads = _surface_neighbours(paths, ROADS, points)
    road_vertices = {n.point: n for n, adjacent in roads.items() if len(adjacent) >= 2}
    return tuple(
        RouteContact(
            road_vertices[n.point],
            n,
            shared_alignment=len(adjacent) == 2
            and adjacent == roads[road_vertices[n.point]],
        )
        for n, adjacent in sorted(
            railway.items(), key=lambda item: (item[0].point, item[0].domain)
        )
        if len(adjacent) >= 2 and n.point in road_vertices
    )


def route_graph(tiles, *, bounds=None):
    """Resolve topology from one provider snapshot and zoom, independent of load order."""
    if len({key[0] for key in tiles}) > 1:
        raise ValueError("transport fragments must use one zoom")
    fragments = ordered_fragments(tiles, bounds)
    seams, unresolved = match_seams(fragments)
    attributes_for = cache(_attributes)
    paths = []
    for index, fragment in enumerate(fragments):
        # A tile retains its fragments for this snapshot. Only matched ends
        # depend on the neighbouring tiles selected by the current window.
        tile = tiles[fragment.tile]
        reuse = isinstance(tile, RouteTile) and (index, 0) not in seams and (index, -1) not in seams
        if reuse and (path := tile.unmatched_paths.get(id(fragment))) is not None:
            paths.append(path)
            continue
        attributes = attributes_for(fragment.tags)
        nodes = tuple(
            _node(fragments, index, vertex, attributes.domain, seams)
            for vertex in range(len(fragment.vertices))
        )
        paths.append(RoutePath((fragment.tile, fragment.feature), attributes, nodes))
        if reuse:
            tile.unmatched_paths[id(fragment)] = paths[-1]
    frontiers = tuple(
        RouteFrontier(paths[path].source, paths[path].nodes[index], peers)
        for (path, index), peers in sorted(unresolved.items())
        if paths[path].nodes[index].cut is not None
        or any(peer not in tiles for peer in peers)
    )
    seam_pairs = tuple(
        sorted(
            {(path, peer) for (path, _), (_, _, peer) in seams.items() if path < peer}
        )
    )
    paths = shared_bridge_approaches(paths)
    portals, rail_bridge_forks, road_bridge_forks = route_mouths(paths)
    road_relays = road_bridge_relays(paths)
    cells = [fragment.cell for fragment in fragments]
    road_bridge_geometry = recover_road_bridge_joins(
        paths,
        cells,
        {portal.structure for portal in portals}
        | {fork.structure for fork in road_bridge_forks}
        | {relay.bridge for relay in road_relays},
    )
    bridge_joints = _rail_bridge_joints(paths) | {
        portal.ground
        for portal in portals
        if portal.structure.domain[2] == "bridge" and portal.ground.domain[0] == "rail"
    }
    protected_rail_ends = bridge_joints | {
        portal.ground for portal in portals if portal.ground.domain[0] == "rail"
    }
    rail_geometry = recover_rail_geometry(
        paths, cells, protected_ends=protected_rail_ends
    )
    moved_joint = (
        bridge_joints
        and rail_geometry is not None
        and any(
            original is not revised
            and any(
                n in bridge_joints and n not in revised.nodes
                for n in (original.nodes[0], original.nodes[-1])
            )
            for original, revised in zip(paths, rail_geometry.paths, strict=True)
        )
    )
    deck_geometry = (
        recover_rail_geometry(
            paths, cells, bridge_joints, protected_ends=protected_rail_ends
        )
        if moved_joint
        else None
    )
    rail_cut_links = route_rail_cut_links(paths)
    return RouteGraph(
        tuple(paths),
        _level_crossings(paths),
        frontiers,
        seam_pairs,
        portals,
        rail_geometry,
        deck_geometry,
        route_bridge_joints(paths),
        road_bridge_geometry,
        route_rail_tunnel_joints(paths),
        rail_bridge_forks,
        route_rail_layer_joins(paths, (*portals, *rail_cut_links)),
        rail_cut_links,
        road_bridge_forks,
        tuple(relay for relay in road_relays if relay.terminal.domain[2] != "tunnel"),
        tuple(relay for relay in road_relays if relay.terminal.domain[2] == "tunnel"),
    )


def _rail_bridge_joints(paths):
    ground, deck = set(), set()
    for path in paths:
        mode, level, structure, floor, indoor = path.attributes.domain
        if mode != "rail" or level is None or floor or indoor:
            continue
        ends = (node for node in (path.nodes[0], path.nodes[-1]) if node.cut is None)
        if structure == "bridge" and level > 0:
            deck.update(node.point for node in ends)
        elif structure == "" and level == 0:
            ground.update(ends)
    return {node for node in ground if node.point in deck}
