"""Map proposed exits to the fitted platforms before facade generation."""

from dataclasses import dataclass
from math import inf

import numpy as np
import shapely

from outshine.architecture.transport.footway_joins import public_footway
from outshine.architecture.transport.walk_graph import (
    local_walk_graph,
    walk_coordinates,
    walk_tree,
)
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import PASSAGE_WIDTH_M

from .hall_concourses import HallConcourse
from .hall_transfers import TransferTrial, plan_transfers
from .surface_platforms import SurfacePlatform


@dataclass(frozen=True, slots=True, eq=False)
class HallRoute:
    platform: SurfacePlatform
    axis: shapely.LineString
    transfers: tuple[TransferTrial, ...]


@dataclass(frozen=True, slots=True, eq=False)
class HallRoutes:
    hall: HallConcourse
    routes: tuple[HallRoute, ...]
    reason: str | None = None


def _graph(transport, layer, extent):
    lines = []
    for geometry, tags in transport:
        if (
            tags.get("level") not in (layer, str(layer))
            or tags.get("layer") not in (None, layer)
            or tags.get("brunnel")
            or not (public_footway(tags) or public_footway(tags, subclass="corridor"))
        ):
            continue
        lines.extend(
            part
            for part in shapely.get_parts(geometry.intersection(extent))
            if part.geom_type == "LineString" and not part.is_empty
        )
    # Intersections in projection are design hypotheses, never built joins.
    lines.sort(key=lambda line: line.wkb)
    return local_walk_graph(lines, PASSAGE_WIDTH_M)


def _entry_axis(graph, previous, start, origin, platform):
    """Shortest prefix to an intersected platform along the retained graph."""
    if platform.footprint.covers(shapely.Point(origin)):
        return None
    choices = []
    for node in (start, *previous):
        if platform.footprint.covers(shapely.Point(node)):
            continue
        for other in graph[node]:
            edge = shapely.LineString([node, other])
            hit = edge.intersection(platform.footprint)
            if hit.is_empty:
                continue
            target = shapely.shortest_line(shapely.Point(node), hit).coords[-1]
            points = walk_coordinates(previous, start, node)
            points[0] = origin
            axis = shapely.LineString([*points, target])
            if axis.is_simple and axis.length > CONTACT_TOLERANCE_M:
                choices.append(axis)
    return min(choices, key=lambda axis: (axis.length, axis.wkb), default=None)


def plan_hall_routes(halls, platforms, transport, extent, forms, rails, pavement=()):
    """Retain one trial per reachable platform without claiming walkability."""
    graphs = {}
    forms = sorted(forms, key=lambda form: form.polygon.wkb)
    for hall in halls:
        if hall.link is None:
            yield HallRoutes(hall, (), "no indoor branch")
            continue
        layer = hall.source_layer
        if layer not in graphs:
            graphs[layer] = _graph(transport, layer, extent)
        graph = graphs[layer]
        origin = hall.link.route.coords[-1]
        start = tuple(np.round(origin, 6))
        if start not in graph:
            yield HallRoutes(hall, (), "no retained junction")
            continue
        previous = walk_tree(graph, start, inf)
        trials = []
        for platform in platforms:
            axis = _entry_axis(graph, previous, start, origin, platform)
            if axis is None:
                continue
            transfers = plan_transfers(
                hall, platform, axis, forms, extent, rails, pavement
            )
            trials.append(HallRoute(platform, axis, transfers))
        trials.sort(key=lambda trial: (trial.axis.length, trial.axis.wkb))
        yield HallRoutes(
            hall, tuple(trials), None if trials else "no mapped platform entry"
        )
