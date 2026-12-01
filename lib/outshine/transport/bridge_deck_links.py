"""Connect mapped bridge carriageways between a solved deck and ground."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.ground_surface import at_grade_width, route_area

from .road_grades import GRADE_LIMITS, carriageway_width
from .route_graph import _attributes


@dataclass(frozen=True, slots=True)
class BridgeDeckLink:
    axis: shapely.LineString
    course: shapely.LineString
    ground_axis: shapely.LineString
    footprint: shapely.Polygon
    deck_edge: shapely.Geometry
    ground_edge: shapely.Geometry
    deck_fill: shapely.Geometry
    width: float
    ground_width: float
    tags: dict
    ground_tags: dict
    key: int


def _orient(axis, point, *, starts_here):
    return axis if (axis.coords[0] == point) == starts_here else shapely.reverse(axis)


def _directions(axis, original, tags):
    route = _attributes(tags)
    if not route.public_modes.intersection({"motor", "bus"}):
        return frozenset()
    sign = 1 if axis.coords[0] == original.coords[0] else -1
    return frozenset(sign * direction for direction in route.directions)


def _ports(rows):
    result = defaultdict(list)
    for axis, tags in rows:
        if (
            tags.get("class") in GRADE_LIMITS
            and axis.geom_type == "LineString"
            and axis.length > 1.0
        ):
            for end in (axis.coords[0], axis.coords[-1]):
                result[end, tags["class"]].append((axis, tags))
    return result


def _link_footprint(parent, axis, ground, width, deck_area, ground_width):
    joined = shapely.LineString([*parent.coords, *axis.coords[1:], *ground.coords[1:]])
    ribbon = route_area(joined, width)
    end, following = np.asarray(shapely.remove_repeated_points(ground).coords)[:2]
    forward = following - end
    forward /= np.linalg.norm(forward)
    lateral = forward[::-1] * [-1, 1]
    reach = joined.length + width
    limits = end + np.array([-reach, reach])[:, None] * lateral
    beyond = shapely.Polygon(np.vstack((limits, limits[::-1] + reach * forward)))
    footprint = ribbon.difference(deck_area).difference(beyond)
    expected = axis.intersection(footprint)
    if (
        footprint.geom_type != "Polygon"
        or footprint.area <= 1
        or expected.length < axis.length - width
        or not footprint.dwithin(shapely.Point(end), 1e-6)
    ):
        return None
    deck_edge = ribbon.intersection(deck_area.boundary)
    ground_edge = ribbon.intersection(shapely.LineString(limits))
    ground_cap = shapely.LineString(
        end + [-ground_width / 2 * lateral, ground_width / 2 * lateral]
    )
    if ground_edge.difference(ground_cap.buffer(0.08)).length > 0.01:
        return None
    deck_edge = deck_edge.intersection(footprint.buffer(1e-6))
    ground_edge = ground_edge.intersection(footprint.buffer(1e-6))
    if min(deck_edge.length, ground_edge.length) < 0.85 * width:
        return None
    fill = ribbon.intersection(deck_area).intersection(deck_edge.buffer(width))
    return joined, footprint, deck_edge, ground_edge, fill


def bridge_deck_links(deck, roads, ground_roads):
    bridges = _ports(roads)
    ground = _ports(ground_roads)
    for raw, tags in roads:
        layer = tags.get("layer", 0)
        if id(raw) in deck.carriageways or layer <= deck.outline_layer:
            continue
        width = carriageway_width(tags)
        kind = tags["class"]
        for endpoint in (raw.coords[0], raw.coords[-1]):
            axis = _orient(raw, endpoint, starts_here=True)
            if not deck.footprint.dwithin(shapely.Point(endpoint), 0.8):
                continue
            previous = [
                (line, info)
                for line, info in bridges[endpoint, kind]
                if id(line) in deck.carriageways
            ]
            following = ground[axis.coords[-1], kind]
            if len(previous) != 1 or len(following) != 1:
                continue
            ((before, before_tags),) = previous
            ((after, after_tags),) = following
            start = _orient(before, endpoint, starts_here=False)
            end = _orient(after, axis.coords[-1], starts_here=True)
            directions = _directions(axis, raw, tags)
            ground_width = at_grade_width(after_tags)
            if (
                not directions
                or _directions(start, before, before_tags) != directions
                or _directions(end, after, after_tags) != directions
                or abs(carriageway_width(before_tags) - width) > 1e-6
                or ground_width is None
            ):
                continue
            result = _link_footprint(
                start, axis, end, width, deck.footprint, ground_width
            )
            if result is None:
                continue
            course, area, upstream, downstream, fill = result
            if fill.intersection(deck.pavement).area < width**2 / 4:
                continue
            yield BridgeDeckLink(
                axis,
                course,
                end,
                area,
                upstream,
                downstream,
                fill,
                width,
                ground_width,
                tags,
                after_tags,
                id(raw),
            )
            break
