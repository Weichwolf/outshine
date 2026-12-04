"""Connect opposing bridge decks through an evidenced shared approach."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import route_area

from .road_bridge_ground_forks import RoadBridgeGroundApproaches, _end_edge
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_class import route_directions
from .route_tiles import geography
from .shared_carriageway_decks import BridgeLayout

CONTACT_M = 2e-6


@dataclass(frozen=True, slots=True)
class _Carriageway:
    source: shapely.LineString
    axis: shapely.LineString
    ends: tuple
    width: float
    grade: float
    layer: int


def _carriageways(roads, contacts, extent):
    for line, tags in roads:
        directions = route_directions(tags)
        width = carriageway_width(tags)
        if (
            tags["class"] != "primary"
            or len(directions) != 1
            or not line.dwithin(extent, 3 * width)
        ):
            continue
        axis = line if 1 in directions else line.reverse()
        layer = tags["layer"]
        keys = np.round(np.asarray(axis.coords)[[0, -1]], 6)
        ends = tuple(contacts.get((layer, tuple(key))) for key in keys)
        if any(
            end is None or end.road is None or abs(end.road.width - width) > CONTACT_M
            for end in ends
        ) or not (ends[0].entry and ends[1].exit):
            continue
        yield _Carriageway(line, axis, ends, width, GRADE_LIMITS[tags["class"]], layer)


def _joined(*pieces):
    return shapely.remove_repeated_points(
        shapely.LineString([xy for piece in pieces for xy in piece.coords]),
        tolerance=1e-7,
    )


def _branch_routes(source):
    routes = defaultdict(list)
    for path in source.road_bridge_graph.paths:
        attributes = path.attributes
        if (
            attributes.domain != ("land", 0, "", "", False)
            or attributes.kind not in GRADE_LIMITS
        ):
            continue
        coords = source.metric(*np.asarray([geography(n.point) for n in path.nodes]).T)
        for points, mode in ((coords, 1), (coords[::-1], -1)):
            if -mode in attributes.directions:
                key = tuple(np.round(points[:2].ravel(), 6))
                routes[key].append(shapely.LineString(points))
    return routes


def _connections(inward, outward):
    a, b = inward.ends[0], outward.ends[1]
    origin = shapely.Point(a.road.axis.coords[-1])
    exit = shapely.Point(b.road.axis.coords[-1])
    if not inward.axis.dwithin(outward.axis, 3 * max(inward.width, outward.width)):
        return None
    links = [
        arm
        for arm in b.junction
        if shapely.Point(arm.axis.coords[-1]).dwithin(origin, CONTACT_M)
    ]
    if len(links) != 1 or not any(
        shapely.Point(arm.axis.coords[-1]).dwithin(exit, CONTACT_M)
        for arm in a.junction
    ):
        return None
    arms = [
        tuple(
            arm
            for arm in end.junction
            if not shapely.Point(arm.axis.coords[-1]).dwithin(other, CONTACT_M)
        )
        for end, other in ((a, exit), (b, origin))
    ]
    main = [
        tuple(
            arm
            for arm in choices
            if abs(arm.width - route.width) <= CONTACT_M and arm.grade == route.grade
        )
        for choices, route in zip(arms, (inward, outward), strict=True)
    ]
    if tuple(map(len, arms)) != (1, 2) or tuple(map(len, main)) != (1, 1):
        return None
    ((inbound_arm,), (outbound_arm,)) = main
    (approach,) = [arm for arm in arms[1] if arm is not outbound_arm]
    return inbound_arm, outbound_arm, links[0], approach


def _layout(inward, outward, connection, routes):
    inbound_arm, outbound_arm, link, approach = connection
    connector = tuple(np.round(np.asarray(link.axis.coords)[::-1].ravel(), 6))
    if len(routes.get(connector, ())) != 1:
        return
    matches = routes.get(
        tuple(np.round(np.asarray(approach.axis.coords).ravel(), 6)), ()
    )
    if len(matches) != 1:
        return
    ramp = matches[0]
    junction_reach = 0.8 * min(inbound_arm.axis.length, outbound_arm.axis.length)
    if (
        junction_reach < 3 * max(inward.width, outward.width)
        or ramp.length < junction_reach
    ):
        return
    direct = inward.ends[1].road.axis, outward.ends[0].road.axis
    mouths = inward.ends[0].road.axis, outward.ends[1].road.axis
    widths = inward.width, outward.width, approach.width, link.width
    grades = np.asarray((inward.grade, outward.grade, approach.grade, link.grade))
    for inbound_fraction, outbound_fraction in ((0.80, 0.90), (0.79, 0.90)):
        tails = (
            substring(direct[0], 0, inbound_fraction * direct[0].length),
            substring(direct[1], 0, outbound_fraction * direct[1].length),
        )
        branches = (
            substring(inbound_arm.axis, 0, junction_reach),
            substring(outbound_arm.axis, 0, junction_reach),
            substring(ramp, 0, 0.7 * ramp.length),
        )
        axes = (
            _joined(tails[0].reverse(), inward.axis.reverse(), mouths[0], branches[0]),
            _joined(tails[1].reverse(), outward.axis, mouths[1], branches[1]),
            branches[2],
            link.axis,
        )
        if any(not axis.is_simple for axis in axes):
            continue
        gates = (*tails, *branches)
        anchors = tuple(
            _end_edge(axis, width)
            for axis, width in zip(gates, (*widths[:2], *widths[:3]), strict=True)
        )
        pads = tuple(
            shapely.Point(axis.coords[-1]).buffer(widths[2] / 2) for axis in mouths
        )
        footprint = shapely.union_all(
            [
                *pads,
                *(
                    route_area(axis, width)
                    for axis, width in zip(axes, widths, strict=True)
                ),
            ],
            grid_size=1e-7,
        )
        if footprint.geom_type != "Polygon" or not footprint.boundary.buffer(
            CONTACT_M
        ).covers(shapely.union_all(anchors)):
            continue
        ground = (*tails, *mouths, *branches, link.axis)
        ground_widths = (*widths[:2], *widths[:2], *widths)
        pavement = shapely.union_all(
            [
                *pads,
                *(
                    route_area(axis, width)
                    for axis, width in zip(ground, ground_widths, strict=True)
                ),
            ],
            grid_size=1e-7,
        )
        yield RoadBridgeGroundApproaches(
            BridgeLayout(
                footprint,
                axes,
                grades,
                anchors,
                tuple(shapely.Point(axis.coords[0]) for axis in gates),
                gates,
            ),
            ground,
            (),
            pavement,
            coupled=True,
        )


def paired_road_bridges(source, roads, contacts, extent):
    if extent is None or not hasattr(source, "road_bridge_graph"):
        return
    candidates = tuple(_carriageways(roads, contacts, extent))
    index = shapely.STRtree([row.axis for row in candidates])
    routes = None
    for a, inward in enumerate(candidates):
        peers = index.query(inward.axis, "dwithin", distance=3 * inward.width)
        for b in sorted(peers):
            outward = candidates[b]
            if a == b or inward.layer != outward.layer:
                continue
            if not (inward.axis.intersects(extent) or outward.axis.intersects(extent)):
                continue
            u, v = (
                np.diff(np.asarray(row.axis.coords)[[0, -1]], axis=0)[0]
                for row in (inward, outward)
            )
            if u @ v > -0.95 * np.linalg.norm(u) * np.linalg.norm(v):
                continue
            connection = _connections(inward, outward)
            if connection is None:
                continue
            if routes is None:
                routes = _branch_routes(source)
            for layout in _layout(inward, outward, connection, routes):
                yield (
                    inward.layer,
                    frozenset({id(inward.source), id(outward.source)}),
                    layout,
                )
