"""Resolve directional ramp merges and lower crossings from the route graph."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from itertools import pairwise, takewhile

import numpy as np
import shapely

from outshine.terrain.ground_surface import route_area

from .bridge_approaches import (
    GroundRoadArm,
    _bridge_feeder_edges,
    _bridge_movements,
    _feeder_walk,
)
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_tiles import geography


@dataclass(frozen=True, slots=True)
class BridgeheadRoads:
    entry: GroundRoadArm
    exit: GroundRoadArm
    trunk: GroundRoadArm
    elevated: shapely.Geometry
    portals: frozenset
    ground_leads: tuple[GroundRoadArm, ...]


def mapped_bridgehead_roads(
    graph, project, approaches, span, layer, station, inward, width
):
    origin, axis = span.origin, span.direction
    seat = origin + station * axis
    across = axis[::-1] * [-1, 1]
    movements = _bridge_movements(graph, "motor")
    tags = _bridge_feeder_edges(graph, "motor")

    @cache
    def position(node):
        return project(*geography(node.point))[0]

    def seat_contact(a, b):
        points = np.stack((position(a), position(b))) - seat
        start, end = (points @ axis) * inward
        if a.domain[1] != layer or b.domain[1] != layer or not start < 0 <= end:
            return None
        xy = points[0] + (points[1] - points[0]) * (-start / (end - start))
        return seat + xy if abs(xy @ across) <= width / 2 else None

    def reaches_deck(a, b):
        return seat_contact(a, b) is not None

    routes = defaultdict(lambda: ([], []))
    for portal in graph.bridge_road_portals:
        node = portal.structure
        if node.domain[2] != "bridge" or (position(node) - seat) @ axis * inward >= 0:
            continue
        ground = approaches.get((node.domain[1], tuple(np.round(position(node), 6))))
        if ground is None:
            continue
        for side, (valid, edges) in enumerate(
            (
                ("motor" in portal.enter_modes and ground.entry, movements[0]),
                ("motor" in portal.exit_modes and ground.exit, movements[1]),
            )
        ):
            if (
                valid
                and (route := _feeder_walk(portal, edges, reaches_deck)) is not None
            ):
                joined, nodes, _ = route
                routes[joined][side].append((portal, ground, nodes[:-1]))

    heads = []
    for edge, (entries, exits) in routes.items():
        if len(entries) != 1 or len(exits) != 1:
            continue
        _, _, entering = entries[0]
        _, _, exiting = exits[0]
        shared = sum(
            1
            for _ in takewhile(
                lambda nodes: nodes[0] == nodes[1],
                zip(reversed(entering), reversed(exiting), strict=False),
            )
        )
        trunk = entering[-shared:]
        branch_inputs = tuple(
            (portal, ground, nodes[: len(nodes) - shared + 1])
            for portal, ground, nodes in (entries[0], exits[0])
        )
        if set(branch_inputs[0][2][:-1]).intersection(branch_inputs[1][2][:-1]):
            continue
        arms, elevated, ground_leads = [], [], []
        for _, ground, nodes in branch_inputs:
            if len(nodes) < 2:
                break
            properties = tags.get(nodes[:2])
            if properties is None:
                break
            arm_width = carriageway_width(properties)
            xyz = np.asarray([position(node) for node in nodes])
            branch = shapely.LineString(np.vstack((ground.points[::-1], xyz[1:])))
            grade = GRADE_LIMITS[properties["class"]]
            arms.append(GroundRoadArm(branch, arm_width, grade))
            ground_leads.append(
                GroundRoadArm(shapely.LineString(ground.points), arm_width, grade)
            )
            elevated.append(route_area(shapely.LineString(xyz), arm_width))
        if len(arms) != 2:
            continue
        through = [tags.get(pair) for pair in pairwise((*trunk, edge[1]))]
        if any(properties is None for properties in through):
            continue
        main = GroundRoadArm(
            shapely.LineString(
                [*(position(node) for node in trunk), seat_contact(*edge)]
            ),
            min(
                sum(arm.width for arm in arms), *(carriageway_width(p) for p in through)
            ),
            min(GRADE_LIMITS[p["class"]] for p in through),
        )
        elevated.append(route_area(main.axis, main.width))
        heads.append(
            BridgeheadRoads(
                *arms,
                main,
                shapely.union_all(elevated),
                frozenset(portal.ground.point for portal, _, _ in branch_inputs),
                tuple(ground_leads),
            )
        )
    return tuple(heads)


def lower_bridgehead_roads(graph, project, head):
    for path in graph.paths:
        _, layer, structure, _, indoor = path.attributes.domain
        if (
            layer
            or structure
            or indoor
            or path.attributes.kind not in GRADE_LIMITS
            or any(node.point in head.portals for node in path.nodes)
        ):
            continue
        positions = np.asarray([geography(node.point) for node in path.nodes])
        axis = shapely.LineString(project(*positions.T))
        if head.elevated.intersection(axis).length <= 1e-6:
            continue
        tags = dict(path.attributes.tags) | {"class": path.attributes.kind}
        yield (
            path.source,
            GroundRoadArm(axis, carriageway_width(tags), GRADE_LIMITS[tags["class"]]),
        )
