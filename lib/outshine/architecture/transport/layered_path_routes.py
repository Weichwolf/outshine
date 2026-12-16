"""Find observed access corridors from a bridge to a ground continuation."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.ground_surface import path_material, path_width

from .route_records import RoutePath
from .route_tiles import THROUGH_TURN_COSINE, geography

ACCESS_MODES = frozenset({"walk", "bicycle"})


@dataclass(frozen=True, slots=True)
class PathApproach:
    route: RoutePath
    axis: shapely.LineString
    direction: int

    @property
    def material(self):
        return path_material(dict(self.route.attributes.tags))

    @property
    def arriving(self):
        return self.route.attributes.modes_in(-self.direction) & ACCESS_MODES

    @property
    def departing(self):
        return self.route.attributes.modes_in(self.direction) & ACCESS_MODES


@dataclass(frozen=True, slots=True)
class LayeredPathRoute:
    source: RoutePath
    axis: shapely.LineString
    bridge: PathApproach
    ground: PathApproach
    toward_ground: frozenset[str]
    toward_bridge: frozenset[str]
    ground_gap_m: float
    width_m: float
    material: str


def _approaches(route, axis):
    for side, direction in ((0, 1), (-1, -1)):
        node = route.nodes[side]
        if node.cut is None:
            yield (
                node,
                PathApproach(
                    route, axis if direction > 0 else axis.reverse(), direction
                ),
            )


def _aligned(first, second, distance_m):
    a, b = (
        np.asarray(approach.axis.interpolate(distance_m).coords[0])
        - np.asarray(approach.axis.coords[0])
        for approach in (first, second)
    )
    return a @ b <= -THROUGH_TURN_COSINE * np.linalg.norm(a) * np.linalg.norm(b)


def layered_path_routes(graph, project, extent):
    bridge_ports = defaultdict(list)
    ground_ports, relative = [], []
    for route in graph.paths:
        attrs = route.attributes
        _mode, layer, structure, floor, indoor = attrs.domain
        tags = dict(attrs.tags)
        if (
            attrs.kind != "path"
            or not attrs.public_modes & ACCESS_MODES
            or tags.get("subclass") == "steps"
            or layer is None
            or floor
            or indoor
            or structure == "tunnel"
            or layer > 0
            and structure != "bridge"
            or not any(node.cut is None for node in (route.nodes[0], route.nodes[-1]))
        ):
            continue
        xy = project(*np.asarray([geography(node.point) for node in route.nodes]).T)
        axis = shapely.LineString(xy)
        if not axis.length or axis.is_closed or not extent.intersects(axis):
            continue
        if structure == "bridge":
            for node, port in _approaches(route, axis):
                bridge_ports[node.point].append(port)
        elif layer == 0:
            ground_ports.extend(port for _, port in _approaches(route, axis))
        elif layer < 0 and axis.is_simple and extent.covers(axis):
            relative.append((route, axis))
    if not ground_ports or not bridge_ports:
        return
    ground_points = shapely.points([port.axis.coords[0] for port in ground_ports])
    index = shapely.STRtree(ground_points)
    for route, axis in relative:
        width = path_width(dict(route.attributes.tags))
        ends = tuple(_approaches(route, axis))
        if len(ends) != 2:
            continue
        possibilities = []
        for (entry, start), (_, finish) in (ends, ends[::-1]):
            start_modes = start.departing | start.arriving
            for bridge in bridge_ports[entry.point]:
                if not start_modes & (bridge.arriving | bridge.departing):
                    continue
                point = shapely.Point(finish.axis.coords[0])
                for ground_index in sorted(index.query(point, "dwithin", width / 2)):
                    ground = ground_ports[ground_index]
                    gap = point.distance(ground_points[ground_index])
                    common = min(width, path_width(dict(ground.route.attributes.tags)))
                    if gap > common / 2 or (
                        gap > 0 and not _aligned(finish, ground, common)
                    ):
                        continue
                    there = bridge.arriving & start.departing & ground.departing
                    back = ground.arriving & start.arriving & bridge.departing
                    if there or back:
                        possibilities.append(
                            LayeredPathRoute(
                                route,
                                start.axis,
                                bridge,
                                ground,
                                there,
                                back,
                                gap,
                                width,
                                path_material(dict(route.attributes.tags)),
                            )
                        )
        if len(possibilities) == 1:
            yield possibilities[0]
