"""Trace mapped ground approaches to elevated road portals."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from itertools import groupby, pairwise

import numpy as np
import shapely
from shapely.ops import substring

from .road_grades import GRADE_LIMITS, carriageway_width
from .route_graph import ROADS
from .route_tiles import geography

DESIGN_TIE_IN_M = 65.0


@dataclass(frozen=True)
class BridgeApproach:
    points: np.ndarray
    entry: bool
    exit: bool
    junction: tuple["GroundRoadArm", ...] = ()


@dataclass(frozen=True, slots=True)
class GroundRoadArm:
    axis: shapely.LineString
    width: float
    grade: float


@dataclass(frozen=True, slots=True)
class MappedBridgeRamp:
    points: np.ndarray
    layer: int
    ground: BridgeApproach
    entry: bool
    exit: bool


@dataclass(frozen=True, slots=True)
class BridgeFeeder:
    axis: shapely.LineString
    width: float
    ground: BridgeApproach
    grade: float
    owned_axes: tuple[tuple[int, shapely.LineString], ...]
    outbound: bool = False


def _tie_in(approach, width):
    points = np.asarray(approach.coords)
    stations = np.r_[0.0, np.linalg.norm(np.diff(points, axis=0), axis=1).cumsum()]
    start = np.maximum(4.0, stations[:-1] + 0.75 * width)
    stop = np.minimum(stations[-1] - 4, stations[1:])
    stop = np.minimum(stop, DESIGN_TIE_IN_M + width)
    valid = stop > start + 1e-3
    if not valid.any():
        return None
    choice = np.clip(DESIGN_TIE_IN_M, start[valid], stop[valid] - 1e-3)
    return substring(
        approach, 0, float(choice[np.argmin(abs(choice - DESIGN_TIE_IN_M))])
    )


def extend_carriageway(line, width, approaches):
    anchors, mouths, extensions = [], [], []
    coords = np.asarray(line.coords)
    for end, approach in enumerate(approaches):
        if approach is None:
            continue
        tied = _tie_in(shapely.LineString(approach.points), width)
        if tied is None:
            return None
        route = np.asarray(tied.coords)
        direction = route[-1] - route[-2]
        side = direction[::-1] * [1, -1] / np.linalg.norm(direction)
        anchors.append(
            shapely.LineString(route[-1] + np.outer([-width / 2, width / 2], side))
        )
        mouths.append(shapely.Point(route[0]))
        extensions.append(tied)
        coords = (
            np.vstack((coords, route[1:])) if end else np.vstack((route[:0:-1], coords))
        )
    return shapely.LineString(coords), anchors, mouths, extensions


def _mode_spokes(paths, on_domain, mode="motor", *, road_tags=None):
    outward = defaultdict(dict)
    kinds = ROADS if mode == "motor" else {"path"}
    for path in paths:
        tags = path.attributes
        if tags.kind not in kinds or not on_domain(tags.domain):
            continue
        properties = dict(tags.tags) if road_tags is not None else None
        for a, b in pairwise(path.nodes):
            if road_tags is not None and tags.kind in GRADE_LIMITS:
                road_tags[a, b] = road_tags[b, a] = properties
            for terminal, peer, direction in ((a, b, 1), (b, a, -1)):
                modes = outward[terminal].setdefault(peer, set())
                if mode in tags.modes_in(direction):
                    modes.add(1)
                if mode in tags.modes_in(-direction):
                    modes.add(-1)
    return outward


def mapped_approaches(graph, project, *, mode="motor"):
    road_tags = {} if mode == "motor" else None
    outward = _mode_spokes(
        graph.paths,
        lambda domain: domain == ("land", 0, "", "", False),
        mode,
        road_tags=road_tags,
    )
    result = {}
    for portal in graph.portals:
        _, layer, role, _, _ = portal.structure.domain
        enter = mode in portal.enter_modes
        exit = mode in portal.exit_modes
        if role != "bridge" or layer <= 0 or not (enter or exit):
            continue
        required = ({-1} if enter else set()) | ({1} if exit else set())
        ground = portal.ground
        points = [ground]
        next_point = portal.ground_next
        explored = {ground}
        while len(points) <= 64:
            choices = [
                peer
                for peer, modes in outward[ground].items()
                if peer not in explored
                and required.issubset(modes)
                and (next_point is None or peer.point == next_point)
            ]
            if len(choices) != 1 or choices[0].cut is not None:
                break
            ground = choices[0]
            points.append(ground)
            explored.add(ground)
            next_point = None
        if len(points) >= 2:
            xy = project(*np.asarray([geography(p.point) for p in points]).T)
            arms = (
                _ground_junction(ground, explored, outward[ground], road_tags, project)
                if road_tags is not None
                else ()
            )
            result[layer, tuple(np.round(xy[0], 6))] = BridgeApproach(
                xy, enter, exit, arms
            )
    return result


def _ground_junction(node, explored, spokes, road_tags, project):
    peers = [
        peer
        for peer, moves in spokes.items()
        if moves
        and peer not in explored
        and peer.cut is None
        and (node, peer) in road_tags
    ]
    if len(peers) < 2:
        return ()
    arms = []
    for peer in sorted(peers, key=lambda peer: peer.point):
        geometry = shapely.LineString(
            project(*np.asarray([geography(node.point), geography(peer.point)]).T)
        )
        tags = road_tags[node, peer]
        arms.append(
            GroundRoadArm(
                geometry, carriageway_width(tags), GRADE_LIMITS[tags["class"]]
            )
        )
    return tuple(arms)


def mapped_bridge_ramps(graph, project, ground_approaches, *, mode="motor"):
    joints = graph.bridge_transitions(mode)
    if not joints:
        return {}
    outward = _mode_spokes(graph.paths, lambda domain: domain[2] == "bridge", mode)
    result = {}
    for joint in joints:
        required = ({-1} if joint.to_upper else set()) | (
            {1} if joint.to_lower else set()
        )
        points = [joint.lower]
        seen = {joint.lower}
        current = joint.lower
        next_point = joint.lower_next
        while len(points) <= 64:
            choices = [
                peer
                for peer, moves in outward[current].items()
                if peer not in seen
                and peer.cut is None
                and required.issubset(moves)
                and (next_point is None or peer.point == next_point)
            ]
            if len(points) > 1 and not choices:
                xy = project(*np.asarray([geography(n.point) for n in points]).T)
                below = current.domain[1]
                land = ground_approaches.get((below, tuple(np.round(xy[-1], 6))))
                if (
                    land is not None
                    and (not joint.to_upper or land.entry)
                    and (not joint.to_lower or land.exit)
                ):
                    key = joint.upper.domain[1], tuple(np.round(xy[0], 6))
                    result[key] = MappedBridgeRamp(
                        xy, below, land, joint.to_upper, joint.to_lower
                    )
                break
            if len(choices) != 1:
                break
            current = choices[0]
            points.append(current)
            seen.add(current)
            next_point = None
    return result


def _enters_bridge_outline(current, following, layer, outline, position):
    if current.point == following.point or following.domain[1] != layer:
        return False
    a, b = position(current), position(following)
    if outline.covers(shapely.Point(a)) or not outline.covers(shapely.Point(b)):
        return False
    crossing = shapely.LineString([a, b]).intersection(outline.boundary)
    return crossing.geom_type == "Point" and not crossing.is_empty


def _feeder_walk(portal, next_nodes, reaches_deck):
    pending = [((portal.structure,), False)]
    selected = None
    for _ in range(128):
        if not pending:
            return selected
        nodes, branched = pending.pop()
        if len(nodes) > 64:
            return None
        current = nodes[-1]
        choices = [
            node
            for node in next_nodes[current]
            if node not in nodes
            and (len(nodes) > 1 or node.point == portal.structure_next)
        ]
        branched |= len(choices) > 1
        for following in choices:
            route = (*nodes, following)
            if reaches_deck(current, following):
                if selected is not None:
                    return None
                selected = (current, following), route, branched
            else:
                pending.append((route, branched))
    return None


def _bridge_motor_edges(graph):
    tags = {}
    for path in graph.bridge_road_paths:
        attributes = path.attributes
        if (
            attributes.domain[2] != "bridge"
            or "motor" not in attributes.public_modes
            or attributes.kind not in GRADE_LIMITS
        ):
            continue
        properties = dict(attributes.tags)
        for a, b in pairwise(path.nodes):
            tags[a, b] = tags[b, a] = properties
    return tags


def _bridge_movements(graph):
    outgoing, incoming = defaultdict(set), defaultdict(set)
    for a, b in graph.connections("motor"):
        if a.domain[2] == b.domain[2] == "bridge":
            outgoing[a].add(b)
            incoming[b].add(a)
    return outgoing, incoming


def mapped_bridge_feeders(
    graph, project, approaches, layer, outline, *, include_single=False
):
    outgoing, incoming = _bridge_movements(graph)
    tags = _bridge_motor_edges(graph)

    @cache
    def position(node):
        return project(*geography(node.point))[0]

    def reaches_deck(current, following):
        return _enters_bridge_outline(current, following, layer, outline, position)

    groups = defaultdict(list)
    exits_from_forks = set()
    for portal in graph.bridge_road_portals:
        node = portal.structure
        if node.domain[2] != "bridge" or node.domain[1] > layer:
            continue
        key = node.domain[1], tuple(np.round(position(node), 6))
        ground = approaches.get(key)
        if ground is None:
            continue
        for sense, modes, edges in (
            (1, portal.enter_modes, outgoing),
            (-1, portal.exit_modes, incoming),
        ):
            if "motor" not in modes:
                continue
            route = _feeder_walk(portal, edges, reaches_deck)
            if route is None:
                continue
            joint, nodes, branched = route
            properties = tags.get(nodes[:2])
            if properties is None:
                continue
            xy = np.asarray([position(n) for n in nodes])
            xy = xy[np.r_[True, np.any(np.diff(xy, axis=0) != 0, axis=1)]]
            owned = []
            for level, run in groupby(nodes, key=lambda n: n.domain[1]):
                points = [position(n) for n in run]
                if len(points) > 1:
                    axis = shapely.LineString(points)
                    if axis.length:
                        owned.append((level, axis))
            group_key = sense, joint
            if sense < 0 and branched:
                exits_from_forks.add(group_key)
            groups[group_key].append(
                BridgeFeeder(
                    shapely.LineString(xy),
                    carriageway_width(properties),
                    ground,
                    GRADE_LIMITS[properties["class"]],
                    tuple(owned),
                    outbound=sense < 0,
                )
            )
    return tuple(
        tuple(group)
        for key, group in groups.items()
        if include_single or len(group) > 1 or key in exits_from_forks
    )
