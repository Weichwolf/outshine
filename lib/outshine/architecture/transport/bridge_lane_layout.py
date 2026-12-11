"""Lay out lane markings along fitted bridge carriageways."""

from collections import defaultdict
from functools import cached_property
from itertools import combinations, pairwise
from math import dist

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    MARKED_GROUND_LANE_WIDTH_M,
    at_grade_width,
    carriageway_material,
    mapped_lane_count,
    route_area,
)

from .balanced_cantilever import deck_band
from .bridge_approach import APPROACH_REACH
from .route_class import route_class, route_directions

MINIMUM_LANE_WIDTH_M = 2.75
TWO_WAY_MARKED_CLASSES = {"trunk", "primary", "secondary", "tertiary"}
EDGE_PAINT_INSET_M = 0.20
PAINT_WIDTH_M = 0.12
DASH_M = 3.0
DASH_PITCH_M = 9.0


def paint_stripes(line, phase=None):
    if phase is None:
        return [line.buffer(PAINT_WIDTH_M / 2, cap_style="flat")]
    return [
        substring(line, max(0, start), min(start + DASH_M, line.length)).buffer(
            PAINT_WIDTH_M / 2, cap_style="flat"
        )
        for start in np.arange(-phase, line.length, DASH_PITCH_M)
        if start + DASH_M > 0
    ]


def _lane_travel(tags):
    oneway = tags.get("oneway")
    if oneway in (1, -1, "yes", "1", "-1"):
        return -1 if oneway in (-1, "-1") else 1
    return 0


def _lane_count(rows, kind, width):
    if not rows or any(not allows_lane_markings(tags) for tags in rows):
        return 0
    bidirectional = all(len(route_directions(tags)) == 2 for tags in rows)
    if (
        kind != "busway"
        and not bidirectional
        and any(not _lane_travel(tags) for tags in rows)
    ):
        return 0
    counts = {count for tags in rows if (count := mapped_lane_count(tags))}
    count = 1
    if len(counts) == 1:
        (count,) = counts
    elif not counts and kind == "busway":
        count = len(route_directions(rows[0]))
    elif not counts and bidirectional:
        if kind not in TWO_WAY_MARKED_CLASSES:
            return 0
        count = 2
    elif not counts:
        nominal = MARKED_GROUND_LANE_WIDTH_M.get(kind)
        if nominal is None:
            return 0
        count = max(1, int(width / nominal))
    return count if width / count >= MINIMUM_LANE_WIDTH_M else 1


def allows_lane_markings(tags):
    return (
        tags.get("lane_markings")
        not in (
            0,
            "0",
            "no",
            "false",
        )
        and carriageway_material(tags) == "road"
    )


def lane_divider_paint(course, width, count, *, origin=None, window=None):
    if count < 2:
        return []
    origin = shapely.Point(course.coords[0]) if origin is None else origin
    anchor = course.project(origin)
    paint = []
    for offset in np.linspace(-width / 2, width / 2, count + 1)[1:-1]:
        stripes = course.offset_curve(offset, quad_segs=2)
        for line in shapely.get_parts(stripes):
            if line.length == 0:
                continue
            station = (
                -line.project(origin)
                if stripes.geom_type == "LineString"
                else course.project(shapely.Point(line.coords[0])) - anchor
            )
            if window is None:
                paint.extend(paint_stripes(line, station % DASH_PITCH_M))
                continue
            for segment in shapely.get_parts(line.intersection(window)):
                if segment.geom_type != "LineString" or segment.length == 0:
                    continue
                start, end = (
                    line.project(shapely.Point(segment.coords[i])) for i in (0, -1)
                )
                if start > end:
                    segment = segment.reverse()
                paint.extend(
                    paint_stripes(segment, (station + min(start, end)) % DASH_PITCH_M)
                )
    return paint


def _edge_paint(course, width):
    edge = width / 2 - EDGE_PAINT_INSET_M
    return [
        stripe
        for offset in (-edge, edge)
        for stripe in paint_stripes(course.offset_curve(offset, quad_segs=2))
    ]


def _fork_pavement(point, arms):
    mouth = shapely.Point(point).buffer(max(width for _, width in arms) / 2)
    bands = [route_area(axis, width) for axis, width in arms]
    overlap = [
        piece
        for a, b in combinations(bands, 2)
        for piece in shapely.get_parts(a.intersection(b))
        if piece.area > 0 and piece.intersects(mouth)
    ]
    return shapely.union_all([mouth, *overlap])


def network_lane_paint(carriageways, footprint, *, edge_lines=False, origin=None):
    routes, ports = defaultdict(list), defaultdict(list)
    carriageway_areas = []
    for axis, tags, width in carriageways:
        count = _lane_count((tags,), route_class(tags), width)
        edges = (
            edge_lines and width >= MINIMUM_LANE_WIDTH_M and allows_lane_markings(tags)
        )
        for part in shapely.get_parts(axis):
            if part.geom_type != "LineString" or part.is_empty:
                continue
            if edge_lines:
                carriageway_areas.append(route_area(part, width))
            if count >= 2 or edges:
                routes[width, count if count >= 2 else 0, edges].append(
                    shapely.normalize(part)
                )
            for point in np.round(np.asarray(part.coords)[[0, -1]], 6):
                ports[tuple(point)].append((part, width))
    if not routes:
        return None
    paint, edges_to_paint = [], []
    for (width, count, edges), axes in routes.items():
        for course in shapely.get_parts(
            shapely.line_merge(shapely.MultiLineString(axes))
        ):
            course = shapely.normalize(course)
            paint.extend(lane_divider_paint(course, width, count, origin=origin))
            if edges:
                edges_to_paint.extend(_edge_paint(course, width))
    if edges_to_paint:
        paved_area = shapely.union_all([footprint, *carriageway_areas])
        reach = EDGE_PAINT_INSET_M + PAINT_WIDTH_M / 2 + CONTACT_TOLERANCE_M
        interior = paved_area.buffer(-reach)
        paint.append(shapely.union_all(edges_to_paint).difference(interior))
    junctions = shapely.union_all(
        [_fork_pavement(point, arms) for point, arms in ports.items() if len(arms) > 2]
    )
    return shapely.union_all(paint).intersection(footprint).difference(junctions)


def bridge_link_paint(link):
    deck_count = _lane_count((link.tags,), route_class(link.tags), link.width)
    ground_count = _lane_count(
        (link.ground_tags,), route_class(link.ground_tags), link.ground_width
    )
    ground = shapely.Polygon()
    if (
        abs(link.width - link.ground_width) <= 1e-6
        and deck_count == ground_count
        and allows_lane_markings(link.ground_tags)
    ):
        ground = route_area(link.ground_axis, link.ground_width).difference(
            link.footprint
        )
    paint = network_lane_paint(
        ((link.course, link.tags, link.width),),
        link.footprint.union(ground),
        edge_lines=True,
    )
    if paint is None:
        return None, None
    return paint.intersection(link.footprint), paint.intersection(ground)


class ApproachRoads:
    def __init__(self, features):
        self.features = features

    @cached_property
    def edges(self):
        graph = defaultdict(dict)
        for name, shape, tags in self.features:
            kind = route_class(tags)
            if (
                name != "transportation"
                or kind == "path"
                or not shape.geom_type.endswith("LineString")
                or (width := at_grade_width(tags)) is None
            ):
                continue
            count = _lane_count((tags,), kind, width)
            direction = _lane_travel(tags)
            for line in shapely.get_parts(shape):
                for a, b in pairwise(line.coords):
                    if a == b:
                        continue
                    for start, stop, travel in ((a, b, direction), (b, a, -direction)):
                        layout = (width, count, travel)
                        if graph[start].setdefault(stop, layout) != layout:
                            graph[start][stop] = None
        return graph

    def extend(self, node, width, count, direction):
        layout = (width, count, direction)
        visited = {node}
        previous = None
        remaining = APPROACH_REACH
        points = []
        while remaining > 0:
            exits = self.edges.get(node, {})
            choices = tuple(point for point in exits if point != previous)
            if len(choices) != 1:
                break
            (stop,) = choices
            if stop in visited or exits[stop] != layout:
                break
            length = dist(node, stop)
            if length > remaining:
                points.append(
                    tuple(
                        np.add(node, (np.subtract(stop, node) * (remaining / length)))
                    )
                )
                break
            points.append(stop)
            previous, node = node, stop
            visited.add(node)
            remaining -= length
        return points


class BridgeRoadPaint:
    def __init__(self, roads, approaches):
        self.index = shapely.STRtree([axis for axis, _ in roads])
        self.properties = tuple(tags for _, tags in roads)
        self.approaches = approaches

    def _course(self, axis, fitted, rows, count, width):
        flows = {
            _lane_travel(self.properties[i])
            * np.sign(
                axis.project(shapely.Point(road.coords[-1]))
                - axis.project(shapely.Point(road.coords[0]))
            )
            for i in rows
            if (road := self.index.geometries[i]).length > 0
        }
        if len(flows) != 1 or 0 in flows:
            return fitted
        (flow,) = flows
        first, last = axis.coords[0], axis.coords[-1]
        prefix = self.approaches.extend(first, width, count, -flow)
        suffix = self.approaches.extend(last, width, count, flow)
        if not prefix and not suffix:
            return fitted
        original = tuple(fitted.coords)
        start = prefix[::-1] if prefix else original[: original.index(first)]
        end = suffix if suffix else original[original.index(last) + 1 :]
        return shapely.LineString([*start, *axis.coords, *end])

    def carriageway(self, axis, kind, width, deck, *, fitted_axis=None):
        rows = [
            i
            for i in self.index.query(axis, predicate="covers")
            if route_class(self.properties[i]) == kind
            and self.index.geometries[i].intersection(deck).length > 0
        ]
        count = _lane_count([self.properties[i] for i in rows], kind, width)
        if not count:
            return None
        fitted = axis if fitted_axis is None else fitted_axis
        course = self._course(axis, fitted, rows, count, width)
        paint = lane_divider_paint(
            course, width, count, origin=shapely.Point(axis.coords[0])
        )
        paint.extend(_edge_paint(course, width))
        return shapely.union_all(paint)

    def mapped_deck(self, routes, footprint, span_length):
        paint = [
            self.carriageway(axis, kind, width, footprint)
            for axis, mode, width, kind in routes
            if mode == "road" and axis.intersection(footprint).length > span_length / 2
        ]
        result = shapely.union_all(paint)
        return None if result.is_empty else result


def _flow(line, tags, span, footprint):
    direction = _lane_travel(tags)
    count = mapped_lane_count(tags)
    if not direction or not count:
        return None
    coords = shapely.get_coordinates(line)
    run = (coords[-1] - coords[0]) @ span.direction
    if abs(run) <= 0.9 * line.length:
        return None
    travel = direction if run > 0 else -direction
    across = span.direction[::-1] * [-1, 1]
    clipped = shapely.get_coordinates(line.intersection(footprint))
    if len(clipped) < 2:
        return None
    lateral = (clipped - span.origin) @ across
    if np.all(lateral < 0):
        side = -1
    elif np.all(lateral > 0):
        side = 1
    else:
        return None
    stations = (clipped - span.origin) @ span.direction
    return side, travel, count, (float(stations.min()), float(stations.max()))


def _lane_counts(span, footprint, roads):
    sides = defaultdict(list)
    marked = True
    for line, tags in roads:
        if (
            line.geom_type == "LineString"
            and line.intersection(footprint).length > span.length * 0.05
        ):
            flow = _flow(line, tags, span, footprint)
            if flow is None:
                return None
            side, travel, count, extent = flow
            sides[side].append((travel, count, extent))
            marked &= tags.get("lane_markings") not in (0, "0", "no", False)
    if set(sides) != {-1, 1}:
        return None
    directions, counts = [], []
    for side in (-1, 1):
        variants = {(travel, count) for travel, count, _ in sides[side]}
        coverage = shapely.union_all(
            [shapely.LineString([(a, 0), (b, 0)]) for _, _, (a, b) in sides[side]]
        ).length
        if len(variants) != 1 or coverage < 0.95 * span.length:
            return None
        ((direction, count),) = variants
        directions.append(direction)
        counts.append(count)
    return (counts, marked) if directions[0] != directions[1] else None


def mapped_deck_lanes(span, footprint, carriageway_m, roads):
    layout = _lane_counts(span, footprint, roads)
    if layout is None:
        return None
    counts, marked = layout
    if carriageway_m / sum(counts) < MINIMUM_LANE_WIDTH_M:
        return None
    offsets = np.linspace(-carriageway_m / 2, carriageway_m / 2, sum(counts) + 1)
    pavement = deck_band(span, 0, span.length, offsets[0], offsets[-1])
    end_tolerance = min(0.5, span.length / 10)
    interior = deck_band(
        span, end_tolerance, span.length - end_tolerance, offsets[0], offsets[-1]
    )
    if not footprint.buffer(2e-6).covers(interior):
        return None
    pavement = pavement.intersection(footprint)
    if not marked:
        return pavement, None
    centre = offsets[counts[0]]
    edges = (
        offsets[0] + EDGE_PAINT_INSET_M,
        centre - 0.10,
        centre + 0.10,
        offsets[-1] - EDGE_PAINT_INSET_M,
    )

    def strip(start, stop, offset):
        return deck_band(
            span, start, stop, offset - PAINT_WIDTH_M / 2, offset + PAINT_WIDTH_M / 2
        )

    paint = [strip(0, span.length, offset) for offset in edges]
    for offset in offsets[1:-1]:
        if offset == centre:
            continue
        paint.extend(
            strip(start, min(start + DASH_M, span.length), offset)
            for start in np.arange(0, span.length, DASH_PITCH_M)
        )
    return pavement, shapely.union_all(paint)
