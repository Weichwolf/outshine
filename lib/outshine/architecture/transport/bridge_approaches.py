"""Trace mapped ground approaches to elevated road portals."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cache
from itertools import groupby, islice, pairwise

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import (
    ROAD_WIDTH,
    GroundRouteReplacement,
    at_grade_width,
    carriageway_material,
    mapped_lane_count,
    marked_ground_carriageway_width,
)

from .passage_pavement import MAXIMUM_GRADE
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_graph import NON_PUBLIC, ROADS
from .route_portals import RoutePortal, _public_modes_in, _spokes, route_portals
from .route_tiles import THROUGH_TURN_COSINE, geography

DESIGN_TIE_IN_M = 65.0


@dataclass(frozen=True)
class BridgeApproach:
    points: np.ndarray
    entry: bool
    exit: bool
    junction: tuple["GroundRoadArm", ...] = ()
    marked_road: "GroundRoadArm | None" = None
    road: "GroundRoadArm | None" = None
    sources: tuple[GroundRouteReplacement, ...] = ()
    bridge_spokes: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True, slots=True)
class GroundRoadArm:
    axis: shapely.LineString
    width: float
    grade: float
    paint_lanes: int = 0
    inferred_service_width: bool = False


@dataclass(frozen=True, slots=True)
class MappedBridgeRamp:
    points: np.ndarray
    layer: int
    ground: BridgeApproach
    entry: bool
    exit: bool


@dataclass(frozen=True, slots=True)
class MappedLaneSection:
    axis: shapely.LineString
    count: int


@dataclass(frozen=True, slots=True)
class BridgeFeeder:
    axis: shapely.LineString
    width: float
    ground: BridgeApproach
    grade: float
    owned_axes: tuple[tuple[int, shapely.LineString], ...]
    outbound: bool = False
    lane_sections: tuple[MappedLaneSection, ...] = ()


def road_tie_in(approach, width, reach_m):
    points = np.asarray(approach.coords)
    stations = np.r_[0.0, np.linalg.norm(np.diff(points, axis=0), axis=1).cumsum()]
    start = np.maximum(4.0, stations[:-1] + 0.75 * width)
    stop = np.minimum(stations[-1] - 4, stations[1:])
    stop = np.minimum(stop, reach_m + width)
    valid = stop > start + 1e-3
    if not valid.any():
        return None
    choice = np.clip(reach_m, start[valid], stop[valid] - 1e-3)
    return substring(approach, 0, float(choice[np.argmin(abs(choice - reach_m))]))


def road_tie_edge(axis, width):
    before, tip = np.asarray(axis.coords)[-2:]
    forward = tip - before
    side = forward[::-1] * [1, -1] / np.linalg.norm(forward)
    return shapely.LineString(tip + np.outer([-width / 2, width / 2], side))


def extend_carriageway(line, width, approaches, *, tie_reaches=None):
    anchors, mouths, extensions = [], [], []
    coords = np.asarray(line.coords)
    for end, approach in enumerate(approaches):
        if approach is None:
            continue
        path = shapely.LineString(approach.points)
        if tie_reaches:
            key = tuple(np.round(approach.points[0], 6))
            reach = tie_reaches.get(key, DESIGN_TIE_IN_M)
        else:
            reach = DESIGN_TIE_IN_M
        tied = road_tie_in(path, width, reach)
        if tied is None:
            return None
        route = np.asarray(tied.coords)
        anchors.append(road_tie_edge(tied, width))
        mouths.append(shapely.Point(route[0]))
        extensions.append(tied)
        coords = (
            np.vstack((coords, route[1:])) if end else np.vstack((route[:0:-1], coords))
        )
    return shapely.LineString(coords), anchors, mouths, extensions


def _mode_spokes(
    paths,
    on_domain,
    mode="motor",
    *,
    road_tags=None,
    road_sources=None,
    modes_in=_public_modes_in,
):
    outward = defaultdict(dict)
    kinds = ROADS if mode == "motor" else {"busway"} if mode == "bus" else {"path"}
    for path in paths:
        tags = path.attributes
        if tags.kind not in kinds or not on_domain(tags.domain):
            continue
        properties = dict(tags.tags) if road_tags is not None else None
        for a, b in pairwise(path.nodes):
            if road_tags is not None and tags.kind in GRADE_LIMITS:
                road_tags[a, b] = road_tags[b, a] = properties
                if road_sources is not None:
                    identifier = properties.get("id") or path.source[1]
                    road_sources[a, b].add(identifier)
                    road_sources[b, a].add(identifier)
            for terminal, peer, direction in ((a, b, 1), (b, a, -1)):
                modes = outward[terminal].setdefault(peer, set())
                if mode in modes_in(tags, direction):
                    modes.add(1)
                if mode in modes_in(tags, -direction):
                    modes.add(-1)
    return outward


def mapped_approaches(graph, project, *, mode="motor"):
    return _mapped_approaches(
        graph.paths, graph.portals, project, mode, _public_modes_in
    )


def _opposite_road_spokes(origin, direction, peers, xy):
    incoming = xy(direction) - xy(origin)
    if not np.any(incoming):
        return ()
    choices = []
    for peer, (arrive, leave) in peers.items():
        if "motor" not in arrive & leave:
            continue
        outgoing = xy(peer) - xy(origin)
        if incoming @ outgoing < -THROUGH_TURN_COSINE * (
            np.linalg.norm(incoming) * np.linalg.norm(outgoing)
        ):
            choices.append(peer)
    return tuple(choices)


def _through_road_mouth(node, bridge_next, ground, spokes, xy):
    if ground is None:
        return None
    choices = _opposite_road_spokes(node.point, bridge_next, spokes[ground], xy)
    if len(choices) != 1:
        return None
    (road_next,) = choices
    receivers = _opposite_road_spokes(node.point, road_next, spokes[node], xy)
    if receivers != (bridge_next,):
        return None
    arrive, leave = spokes[node][bridge_next]
    incoming, outgoing = spokes[ground][road_next]
    return RoutePortal(
        ground,
        node,
        road_next,
        bridge_next,
        frozenset(incoming & leave),
        frozenset(arrive & outgoing),
    )


def mapped_through_bridge_approaches(graph, project):
    roads = tuple(
        path
        for path in graph.bridge_road_paths
        if path.attributes.kind in GRADE_LIMITS
        and "motor" in path.attributes.public_modes
    )
    bridge_ends = {
        node
        for path in roads
        if path.attributes.domain[2] == "bridge"
        and path.attributes.domain[1] is not None
        and path.attributes.domain[1] > 0
        and path.attributes.domain[3:] == ("", False)
        for node in (path.nodes[0], path.nodes[-1])
        if node.cut is None
    }
    if not bridge_ends:
        return {}
    levels_at_mouth = Counter(node.point for node in bridge_ends)
    spokes = _spokes(roads, bridge_ends)
    ground = {
        node.point: node for node in spokes if node.domain == ("land", 0, "", "", False)
    }

    @cache
    def xy(point):
        return np.ravel(project(*geography(point)))

    through = {}
    for path in roads:
        if len(path.attributes.directions) != 2:
            continue
        a, b = path.nodes[0], path.nodes[-1]
        if (
            a not in bridge_ends
            or b not in bridge_ends
            or levels_at_mouth[a.point] != 1
            or levels_at_mouth[b.point] != 1
            or max(len(spokes[a]), len(spokes[b])) <= 1
        ):
            continue
        ports = tuple(
            _through_road_mouth(node, peer.point, ground.get(node.point), spokes, xy)
            for node, peer in ((a, path.nodes[1]), (b, path.nodes[-2]))
        )
        if all(ports):
            through[path] = ports
    if not through:
        return {}
    portals = tuple(dict.fromkeys(port for ports in through.values() for port in ports))
    claims = Counter(port.structure for port in portals)
    approaches = _mapped_approaches(
        roads,
        tuple(port for port in portals if claims[port.structure] == 1),
        project,
        "motor",
        _public_modes_in,
        use_road_prefix=True,
    )
    layouts = {}
    for path, ports in through.items():
        if any(claims[p.structure] != 1 for p in ports):
            continue
        keys = tuple(
            (p.structure.domain[1], tuple(np.round(xy(p.ground.point), 6)))
            for p in ports
        )
        if all(key in approaches for key in keys):
            layouts[path] = {key: approaches[key] for key in keys}
    return layouts


def mapped_relay_landings(graph, project):
    portals = tuple(
        RoutePortal(
            relay.terminal,
            relay.bridge,
            relay.ground_next,
            relay.course[0].point,
            relay.inbound,
            relay.outbound,
        )
        for relay in graph.road_bridge_relays
        if relay.ground_next is not None
    )
    return _mapped_approaches(
        graph.paths, portals, project, "motor", _public_modes_in, use_road_prefix=True
    )


def mapped_relay_approaches(graph, project):
    landings = mapped_relay_landings(graph, project)
    for relay in graph.road_bridge_relays:
        if relay.ground_next is None:
            continue
        layer = relay.bridge.domain[1]
        xy = project(*np.asarray([geography(node.point) for node in relay.course]).T)
        landing = landings.get((layer, tuple(np.round(xy[-1], 6))))
        if landing is None or landing.road is None:
            continue
        tail = np.asarray(landing.road.axis.coords)
        course = shapely.LineString(np.vstack((xy, tail[1:])))
        tags = dict(relay.tags)
        if tags["class"] not in GRADE_LIMITS or not course.is_simple:
            continue
        road = GroundRoadArm(
            course,
            min(landing.road.width, carriageway_width(tags)),
            min(landing.road.grade, GRADE_LIMITS[tags["class"]]),
        )
        yield (
            (layer, tuple(np.round(xy[0], 6))),
            BridgeApproach(
                np.asarray(course.coords),
                landing.entry,
                landing.exit,
                road=road,
                sources=landing.sources,
            ),
        )


def mapped_bridge_fork_courses(graph, project):
    forks = getattr(graph, "road_bridge_forks", ())
    if not forks:
        return
    ends = defaultdict(list)
    for path in graph.paths:
        if path.attributes.kind not in GRADE_LIMITS:
            continue
        for nodes in (path.nodes, path.nodes[::-1]):
            ends[nodes[0], nodes[1].point].append((nodes, path))
    for fork in forks:
        keys = (
            (fork.structure, fork.structure_next),
            *((fork.ground, spoke) for spoke in fork.ground_spokes),
        )
        courses = []
        for key in keys:
            matches = ends.get(key, ())
            if len(matches) != 1:
                break
            ((nodes, path),) = matches
            axis = shapely.LineString(
                project(*np.asarray([geography(n.point) for n in nodes]).T)
            )
            courses.append((axis, dict(path.attributes.tags) | {"id": path.source[1]}))
        if len(courses) == len(keys):
            yield fork, courses


def bridge_contact_kind(tags):
    kind = tags.get("class")
    if kind == "busway":
        return kind
    if kind == "service" and (
        tags.get("access") in NON_PUBLIC or tags.get("motor_vehicle") in NON_PUBLIC
    ):
        return kind
    return "motor"


def mapped_carriageway_approaches(graph, project, kind):
    paths = tuple(path for path in graph.paths if path.attributes.kind == kind)
    mode = "bus" if kind == "busway" else "motor"

    def construction_modes(attributes, direction):
        return (mode,) if direction in attributes.directions else ()

    portals = route_portals(paths, modes_in=construction_modes)
    return _mapped_approaches(paths, portals, project, mode, construction_modes)


def bridge_approach_sets(source, motor, roads):
    kinds = {bridge_contact_kind(tags) for _, tags in roads}
    return {"motor": motor} | {
        kind: getattr(source, f"{kind}_bridge_approaches", {})
        for kind in kinds - {"motor"}
    }


def _mapped_approaches(
    paths, portals, project, mode, modes_in, *, use_road_prefix=False
):
    if not portals:
        return {}
    road_tags = {} if mode in {"motor", "bus"} else None
    road_sources = defaultdict(set)
    outward = _mode_spokes(
        paths,
        lambda domain: domain == ("land", 0, "", "", False),
        mode,
        road_tags=road_tags,
        road_sources=road_sources,
        modes_in=modes_in,
    )
    result = {}
    for portal in portals:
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
        arms = ()
        while len(points) <= 64:
            if (
                next_point is None
                and road_tags is not None
                and len(outward[ground]) > 2
            ):
                arms = _ground_junction(
                    ground, explored, outward[ground], road_tags, project
                )
                if arms:
                    break
            choices = [
                peer
                for peer, modes in outward[ground].items()
                if peer not in explored
                and required.issubset(modes)
                and (next_point is None or peer.point == next_point)
            ]
            if len(choices) != 1:
                break
            ground = choices[0]
            points.append(ground)
            if ground.cut is not None:
                break
            explored.add(ground)
            next_point = None
        if len(points) >= 2:
            xy = project(*np.asarray([geography(p.point) for p in points]).T)
            road = _ground_road(points, xy, road_tags, use_prefix=use_road_prefix)
            bridge_spokes = ()
            if portal.second_structure_next is not None:
                spokes = (portal.structure_next, portal.second_structure_next)
                coordinates = project(*np.asarray([geography(p) for p in spokes]).T)
                bridge_spokes = tuple(map(tuple, np.round(coordinates, 6)))
                if road is None:
                    road = _ground_road(points[:2], xy[:2], road_tags)
            result[layer, tuple(np.round(xy[0], 6))] = BridgeApproach(
                xy,
                enter,
                exit,
                arms,
                _marked_ground_arm(points, xy, road_tags),
                road,
                tuple(
                    GroundRouteReplacement(
                        next(iter(owners)), shapely.LineString(segment)
                    )
                    for edge, segment in zip(
                        pairwise(points), pairwise(xy), strict=True
                    )
                    if len(owners := road_sources.get(edge, ())) == 1
                    and 0 not in owners
                ),
                bridge_spokes,
            )
    return result


def _ground_road(nodes, xy, road_tags, *, use_prefix=False):
    if road_tags is None:
        return None
    design = None
    end = 0
    inferred_service_width = True
    for edge in pairwise(nodes):
        tags = road_tags.get(edge)
        width = None
        if tags is not None:
            width = at_grade_width(tags) if use_prefix else carriageway_width(tags)
        here = (width, GRADE_LIMITS[tags["class"]]) if width is not None else None
        if here is None or (design is not None and design != here):
            if use_prefix:
                break
            return None
        design = here
        end += 1
        inferred_service_width &= (
            tags["class"] == "service" and "width" not in tags and "lanes" not in tags
        )
    if design is None:
        return None
    width, grade = design
    return GroundRoadArm(
        shapely.LineString(xy[: end + 1]),
        width,
        grade,
        inferred_service_width=inferred_service_width,
    )


def _marked_ground_arm(nodes, points, road_tags):
    if road_tags is None:
        return None
    tags = road_tags.get(tuple(nodes[:2]), {})
    width = marked_ground_carriageway_width(tags)
    if width is None:
        return None
    grade = GRADE_LIMITS[tags["class"]]
    count = mapped_lane_count(tags)
    marked = _allows_lane_paint(tags)
    stop = 2
    for edge in islice(pairwise(nodes), 1, None):
        tags = road_tags.get(edge, {})
        if (
            marked_ground_carriageway_width(tags) != width
            or GRADE_LIMITS[tags["class"]] != grade
        ):
            break
        marked &= _allows_lane_paint(tags)
        stop += 1
    return GroundRoadArm(
        shapely.LineString(points[:stop]), width, grade, count if marked else 0
    )


def _allows_lane_paint(tags):
    return carriageway_material(tags) == "road" and tags.get("lane_markings") not in (
        0,
        "0",
        "no",
    )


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
    contacts_per_upper = Counter(joint.upper for joint in joints)
    outward = _mode_spokes(graph.paths, lambda domain: domain[2] == "bridge", mode)
    result = {}
    for joint in joints:
        if contacts_per_upper[joint.upper] != 1:
            continue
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


def _path_deck_entry(current, following, layer, outline, position):
    if current.point == following.point or following.domain[1] != layer:
        return None
    origin, end = position(current), position(following)
    start = shapely.Point(origin)
    if outline.contains(start):
        return None
    link = shapely.LineString([origin, end])
    interior = [
        part
        for part in shapely.get_parts(link.intersection(outline))
        if part.geom_type == "LineString"
        and part.length > 2e-6
        and outline.contains(part.interpolate(0.5, normalized=True))
    ]
    if not interior:
        return None
    first = min(interior, key=lambda part: part.distance(start))
    stations = shapely.line_locate_point(link, shapely.points(first.coords))
    station = float(stations.min() + min(first.length, ROAD_WIDTH["path"]) / 2)
    return np.asarray(link.interpolate(station).coords[0])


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
            and (
                len(nodes) > 1
                or node.point in (portal.structure_next, portal.second_structure_next)
            )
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


def _bridge_feeder_edges(graph, mode):
    tags = {}
    paths = graph.bridge_road_paths if mode == "motor" else graph.paths
    kinds = GRADE_LIMITS if mode == "motor" else {"path"}
    for path in paths:
        attributes = path.attributes
        if (
            attributes.domain[2] != "bridge"
            or mode not in attributes.public_modes
            or attributes.kind not in kinds
        ):
            continue
        properties = dict(attributes.tags)
        for a, b in pairwise(path.nodes):
            tags[a, b] = tags[b, a] = properties
    return tags


def _bridge_movements(graph, mode, path_edges=None):
    outgoing, incoming = defaultdict(set), defaultdict(set)
    shared = set(graph.connections("walk")) if mode == "bicycle" else None
    for a, b in graph.connections(mode):
        if a.domain[2] == b.domain[2] == "bridge" and (
            shared is None
            or ((a, b) in shared and ((a, b) in path_edges or a.point == b.point))
        ):
            outgoing[a].add(b)
            incoming[b].add(a)
    return outgoing, incoming


def _mapped_lane_sections(nodes, position, tags):
    def lane_count(edge):
        return mapped_lane_count(tags.get(edge, {}))

    edges = [(a, b) for a, b in pairwise(nodes) if a.point != b.point]
    for count, run in groupby(edges, key=lane_count):
        if not count:
            continue
        first, *rest = run
        points = [position(first[0]), position(first[1])]
        points.extend(position(b) for _, b in rest)
        yield MappedLaneSection(shapely.LineString(points), count)


def mapped_bridge_feeders(
    graph, project, approaches, layer, outline, *, include_single=False, mode="motor"
):
    tags = _bridge_feeder_edges(graph, mode)
    outgoing, incoming = _bridge_movements(graph, mode, tags)

    @cache
    def position(node):
        return project(*geography(node.point))[0]

    def reaches_deck(current, following):
        if mode == "motor":
            return _enters_bridge_outline(current, following, layer, outline, position)
        return (
            _path_deck_entry(current, following, layer, outline, position) is not None
        )

    groups = defaultdict(list)
    exits_from_forks = set()
    portals = graph.bridge_road_portals if mode == "motor" else graph.portals
    for portal in portals:
        node = portal.structure
        if node.domain[2] != "bridge" or node.domain[1] > layer:
            continue
        key = node.domain[1], tuple(np.round(position(node), 6))
        ground = approaches.get(key)
        if ground is None:
            continue
        seen = set()
        for sense, modes, edges in (
            (1, portal.enter_modes, outgoing),
            (-1, portal.exit_modes, incoming),
        ):
            if mode not in modes or (mode == "bicycle" and "walk" not in modes):
                continue
            route = _feeder_walk(portal, edges, reaches_deck)
            if route is None:
                continue
            joint, nodes, branched = route
            properties = tags.get(nodes[:2])
            if properties is None or (mode != "motor" and nodes in seen):
                continue
            seen.add(nodes)
            xy = np.asarray([position(n) for n in nodes])
            if mode != "motor":
                xy[-1] = _path_deck_entry(*joint, layer, outline, position)
            xy = xy[np.r_[True, np.any(np.diff(xy, axis=0) != 0, axis=1)]]
            owned = []
            for level, run in groupby(nodes, key=lambda n: n.domain[1]):
                points = [xy[-1] if n == nodes[-1] else position(n) for n in run]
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
                    carriageway_width(properties)
                    if mode == "motor"
                    else ROAD_WIDTH["path"],
                    ground,
                    GRADE_LIMITS[properties["class"]]
                    if mode == "motor"
                    else MAXIMUM_GRADE,
                    tuple(owned),
                    outbound=sense < 0,
                    lane_sections=tuple(_mapped_lane_sections(nodes, position, tags))
                    if mode == "motor"
                    else (),
                )
            )
    return tuple(
        tuple(group)
        for key, group in groups.items()
        if include_single or len(group) > 1 or key in exits_from_forks
    )
