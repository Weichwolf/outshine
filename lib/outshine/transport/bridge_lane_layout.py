"""Lay out lane markings along fitted bridge carriageways."""

from collections import defaultdict

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import (
    MARKED_GROUND_LANE_WIDTH_M,
    carriageway_material,
    mapped_lane_count,
)

from .balanced_cantilever import deck_band
from .route_class import route_class

MINIMUM_LANE_WIDTH_M = 2.75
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


class BridgeRoadPaint:
    def __init__(self, roads):
        self.index = shapely.STRtree([axis for axis, _ in roads])
        self.properties = tuple(tags for _, tags in roads)

    def carriageway(self, axis, kind, width, deck, *, fitted_axis=None):
        rows = [
            self.properties[i]
            for i in self.index.query(axis, predicate="covers")
            if route_class(self.properties[i]) == kind
            and self.index.geometries[i].intersection(deck).length > 0
        ]
        if not rows or any(
            tags.get("oneway") not in (1, -1, "yes", "1", "-1")
            or tags.get("lane_markings") in (0, "0", "no", "false")
            or carriageway_material(tags) != "road"
            for tags in rows
        ):
            return None
        counts = {count for tags in rows if (count := mapped_lane_count(tags))}
        count = 1
        if len(counts) == 1:
            (count,) = counts
        elif not counts:
            nominal = MARKED_GROUND_LANE_WIDTH_M.get(kind)
            if nominal is None:
                return None
            count = max(1, int(width / nominal))
        count = count if width / count >= MINIMUM_LANE_WIDTH_M else 1
        course = axis if fitted_axis is None else fitted_axis
        edge = width / 2 - EDGE_PAINT_INSET_M
        paint = []
        separators = np.linspace(-width / 2, width / 2, count + 1)[1:-1]
        for offset in (-edge, edge, *separators):
            for line in shapely.get_parts(course.offset_curve(offset, quad_segs=2)):
                if line.length == 0:
                    continue
                phase = (
                    None
                    if abs(offset) == edge
                    else course.project(shapely.Point(line.coords[0])) % DASH_PITCH_M
                )
                paint.extend(paint_stripes(line, phase))
        return shapely.union_all(paint).intersection(deck)

    def mapped_deck(self, routes, footprint, span_length):
        paint = [
            self.carriageway(axis, kind, width, footprint)
            for axis, mode, width, kind in routes
            if mode == "road" and axis.intersection(footprint).length > span_length / 2
        ]
        result = shapely.union_all(paint)
        return None if result.is_empty else result


def _flow(line, tags, span, footprint):
    oneway = tags.get("oneway")
    count = str(tags.get("lanes", ""))
    if (
        oneway not in (1, -1, "1", "-1", "yes")
        or not count.isdecimal()
        or int(count) < 1
    ):
        return None
    coords = shapely.get_coordinates(line)
    run = (coords[-1] - coords[0]) @ span.direction
    if abs(run) <= 0.9 * line.length:
        return None
    travel = (1 if run > 0 else -1) * (-1 if oneway in (-1, "-1") else 1)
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
    return side, travel, int(count), (float(stations.min()), float(stations.max()))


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
