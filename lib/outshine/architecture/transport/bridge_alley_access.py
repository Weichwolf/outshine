"""Keep frontage access while closing a redundant alley mouth at a sidewalk."""

from dataclasses import replace
from math import dist

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import (
    ROAD_AXIS_SNAP_M,
    GroundRouteReplacement,
    at_grade_width,
    ground_route_source,
    route_area,
)

from .bridge_approach import APPROACH_REACH
from .bridge_ground_crossings import ordinary_crosswalk
from .bridge_walk_sharing import local_walk_graph, walk_detour_path
from .driveway_bypasses import THROUGH_STREETS
from .route_graph import _attributes

ALLEY_TAGS = frozenset({"class", "service", "surface", "id"})
ACCESS_LIMITS = frozenset(
    {"maxheight", "maxwidth", "maxlength", "maxweight", "maxaxleload"}
)
SIDEWALK_REACH_WIDTHS = 3


def _retained_access(retained, rows, blocked, width, modes):
    start = retained.coords[0]
    reach = shapely.Point(start).buffer(APPROACH_REACH)
    snap = width / 12
    lines, streets = [retained.intersection(reach).difference(blocked)], []
    for part, tags in rows:
        kind = tags.get("class")
        if kind not in THROUGH_STREETS and kind != "service":
            continue
        attr = _attributes(tags)
        if (
            (at_grade_width(tags) or 0) < width
            or len(attr.directions) != 2
            or not modes <= attr.public_modes
            or tags.keys() & ACCESS_LIMITS
            or any(key.endswith(":conditional") for key in tags)
        ):
            continue
        pieces = tuple(
            line
            for line in shapely.get_parts(part.intersection(reach).difference(blocked))
            if line.geom_type == "LineString" and line.length > snap
        )
        lines.extend(pieces)
        if kind in THROUGH_STREETS:
            streets.extend(pieces)
    if not streets:
        return False
    graph = local_walk_graph(lines, width)
    origin = tuple(np.round(start, 6))
    receivers = shapely.STRtree(streets)
    return any(
        origin != node
        and receivers.query(shapely.Point(node), "dwithin", distance=snap).size
        and walk_detour_path(graph, origin, node, APPROACH_REACH) is not None
        for node in sorted(graph, key=lambda xy: (dist(start, xy), xy))
    )


def _alley_mouth(end, alley, tags, rows, deck, fixed, buildings):
    if (
        tags.get("class") != "service"
        or tags.get("service") != "alley"
        or tags.keys() - ALLEY_TAGS
        or not any(deck.contains(port) for port in end.inside.boundary.geoms)
        or not alley.buffer(ROAD_AXIS_SNAP_M).covers(end.outside)
    ):
        return None
    lead = end.outside
    corridor = route_area(lead, end.width)
    walks = [
        route_area(path, width)
        for path, props in rows
        if ordinary_crosswalk(props)
        and path.crosses(lead)
        and (width := at_grade_width(props)) is not None
        and path.distance(end.seam) <= SIDEWALK_REACH_WIDTHS * end.width
    ]
    if not walks:
        return None
    overlap = corridor.intersection(shapely.union_all(walks))
    if overlap.area <= 1e-7:
        return None
    station = max(
        shapely.line_locate_point(
            lead, shapely.points(shapely.get_coordinates(overlap))
        )
    )
    station += 4 * ROAD_AXIS_SNAP_M
    if station >= lead.length:
        return None
    cut = substring(lead, 0, station)
    retained = substring(lead, station, lead.length)
    if route_area(cut, end.width).intersects(fixed):
        return None
    frontage = buildings.query(cut, "dwithin", distance=end.width)
    if not shapely.dwithin(buildings.geometries[frontage], retained, end.width).all():
        return None
    for part, props in rows:
        if part.equals(alley) or ordinary_crosswalk(props) and part.crosses(cut):
            continue
        if cut.intersects(part) or cut.dwithin(part.boundary, end.width / 2):
            return None
    others = tuple((part, props) for part, props in rows if not part.equals(alley))
    if not _retained_access(
        retained, others, deck.union(fixed), end.width, _attributes(tags).public_modes
    ):
        return None
    removed = shapely.line_merge(
        shapely.union_all((end.inside, cut), grid_size=ROAD_AXIS_SNAP_M / 8)
    )
    if removed.geom_type != "LineString":
        return None
    return GroundRouteReplacement(ground_route_source(alley, tags), removed)


def close_alley_mouth(crossing, deck, routes, fixed, buildings):
    for end in sorted(
        crossing.road_ends, key=lambda item: tuple(item.seam.centroid.coords[0])
    ):
        area = end.seam.centroid.buffer(
            APPROACH_REACH + SIDEWALK_REACH_WIDTHS * end.width
        )
        nearby = routes.query(area) if hasattr(routes, "query") else routes
        rows = tuple(
            (part, tags)
            for geometry, tags in nearby
            for part in shapely.get_parts(geometry)
            if part.geom_type == "LineString" and part.intersects(area)
        )
        for source in crossing.joins:
            matching = [
                (part, tags)
                for part, tags in rows
                if part.buffer(ROAD_AXIS_SNAP_M).covers(end.inside)
                and source.covers(part)
            ]
            if len(matching) != 1:
                continue
            ((part, tags),) = matching
            replacement = _alley_mouth(end, part, tags, rows, deck, fixed, buildings)
            if replacement is None:
                continue
            joins = crossing.joins.copy()
            joins[source] = joins[source].difference(route_area(part, end.width))
            if joins[source].is_empty:
                del joins[source]
            revised = replace(
                crossing,
                joins=joins,
                seams=tuple(seam for seam in crossing.seams if seam != end.seam),
                road_ends=tuple(port for port in crossing.road_ends if port is not end),
            )
            return revised, replacement
    return None
