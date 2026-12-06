"""Retain aligned bridge connectors and identify mapped deck mouths."""

from collections import defaultdict
from typing import NamedTuple

import numpy as np
import shapely

from outshine.terrain.ground_surface import ROAD_AXIS_SNAP_M

from .bridge_approaches import bridge_contact_kind
from .route_class import route_directions


class RoadEnd(NamedTuple):
    point: tuple[float, float]
    inward: np.ndarray
    arriving: bool
    leaving: bool


def _ends(line, tags):
    directions = route_directions(tags)
    for endpoint, neighbor, leaving in ((0, 1, 1), (-1, -2, -1)):
        point = line.coords[endpoint]
        yield RoadEnd(
            point,
            np.subtract(line.coords[neighbor], point),
            -leaving in directions,
            leaving in directions,
        )


def _connection_key(end, tags):
    return end.point, tags["class"], bridge_contact_kind(tags)


def _continues(first, second):
    return (
        first.arriving and second.leaving or first.leaving and second.arriving
    ) and (first.inward @ second.inward < 0)


def connected_road_pieces(routes):
    """Extend long aligned carriers through their connected short fragments."""
    routes = tuple(routes)
    pending = [
        i for i, (line, _, _, width) in enumerate(routes) if line.length >= 2 * width
    ]
    retained = set(pending)
    if not pending or len(retained) == len(routes):
        return (routes[i] for i in pending)
    short = defaultdict(list)
    for i, (line, _, tags, _) in enumerate(routes):
        if i in retained:
            continue
        for end in _ends(line, tags):
            short[tags.get("layer", 1), _connection_key(end, tags)].append((i, end))
    while pending:
        line, _, tags, _ = routes[pending.pop()]
        for end in _ends(line, tags):
            key = tags.get("layer", 1), _connection_key(end, tags)
            for i, other in short.get(key, ()):
                if i not in retained and _continues(end, other):
                    retained.add(i)
                    pending.append(i)
    return (routes[i] for i in sorted(retained))


def carried_road_ends(upper, carried):
    owned = defaultdict(list)
    for piece, key, _, _ in carried:
        owned[key].append(piece)
    ends = defaultdict(list)
    for geom, tags in upper:
        pieces = owned.get(id(geom))
        if not pieces:
            continue
        for line in shapely.get_parts(geom):
            if line.geom_type != "LineString" or line.is_empty:
                continue
            if (
                geom.geom_type == "MultiLineString"
                and not shapely.covers(line.buffer(ROAD_AXIS_SNAP_M), pieces).any()
            ):
                continue
            for end in _ends(line, tags):
                ends[_connection_key(end, tags)].append(end)
    return ends


def is_road_landing(line, tags, outline, width, mouths):
    if line.geom_type != "LineString":
        return False
    for end in _ends(line, tags):
        if not any(
            _continues(end, other)
            for other in mouths.get(_connection_key(end, tags), ())
        ):
            continue
        local = line.intersection(outline.buffer(width / 2))
        if (
            local.geom_type == "LineString"
            and local.length <= width
            and local.boundary.covers(shapely.Point(end.point))
        ):
            return True
    return False
