"""Fit a raised landing and two flights inside a mapped footbridge outline."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.ground_surface import ROAD_WIDTH
from outshine.transport.stairs import riser_layout
from outshine.transport.water_span import WaterSpan, crosses_water

OUTLINE_TOLERANCE_M = 0.10
SOFFIT_DEPTH_M = 0.55
LANDING_CLEARANCE_M = 2.40
RAMP_STRIP_WIDTH_M = 0.65
RAMP_EDGE_MARGIN_M = 0.25
STAIR_CLEAR_WIDTH_M = 1.20


@dataclass(frozen=True)
class StairRoute:
    anchors: np.ndarray
    ramp_flights: tuple[bool, bool]
    axes: frozenset[shapely.LineString]


@dataclass(frozen=True)
class SteppedBridge:
    anchors: np.ndarray
    heights: np.ndarray
    stations: np.ndarray
    treads: np.ndarray
    ramp_flights: tuple[bool, bool]

    def elevation(self, station):
        return np.interp(station, self.anchors, self.heights)


def stepped_route(footprint, span, flights, landings, approaches, other_modes, water):
    if any(
        line.intersection(footprint).length > ROAD_WIDTH["path"] for line in other_modes
    ):
        return None
    evidence = footprint.buffer(OUTLINE_TOLERANCE_M)
    uphill = {}
    for flight, ramp in flights.items():
        if not evidence.covers(flight):
            continue
        for line in (flight, shapely.reverse(flight)):
            bank, crown = line.coords[0], line.coords[-1]
            if bank in approaches and not water.covers(shapely.Point(bank)):
                variants = uphill.setdefault(crown, {}).setdefault(bank, {})
                variants[shapely.normalize(flight)] = ramp
    candidates = {}
    for landing, mode, _, _ in landings:
        if mode != "pedestrian" or not evidence.covers(landing):
            continue
        start, end = landing.coords[0], landing.coords[-1]
        if start not in uphill or end not in uphill:
            continue
        if len(uphill[start]) != 1 or len(uphill[end]) != 1:
            continue
        ((first, first_flights),) = uphill[start].items()
        ((last, last_flights),) = uphill[end].items()
        anchors = (first, start, end, last)
        if not crosses_water(shapely.LineString(anchors), water):
            continue
        ramps = (any(first_flights.values()), any(last_flights.values()))
        if anchors[::-1] < anchors:
            anchors, ramps = anchors[::-1], ramps[::-1]
        axes = frozenset({*first_flights, shapely.normalize(landing), *last_flights})
        if previous := candidates.get(anchors):
            axes = axes | previous[1]
        candidates[anchors] = ramps, axes
    if len(candidates) != 1:
        return None
    anchors, (ramp_flights, axes) = candidates.popitem()
    points = np.array(anchors)
    projected = (points - span.origin) @ span.direction
    if projected[-1] < projected[0]:
        projected = projected[::-1].copy()
        ramp_flights = ramp_flights[::-1]
    if np.any(np.diff(projected) <= 0):
        return None
    return StairRoute(projected, ramp_flights, axes)


def bridge_frame(span: WaterSpan):
    x, y = span.direction
    return np.array([[x, y], [-y, x]])


def _flight(stations, heights):
    run = np.diff(stations)
    result = riser_layout(heights, run, None)
    if result is None:
        return None
    _, treads, _ = result
    risers = len(treads) - 1
    spacing = run[0] / risers
    cuts = stations[0] + spacing * (np.arange(risers) + 0.5)
    return cuts, treads


def fit_stepped_bridge(source, crossing, water):
    route = crossing.stair_route
    anchors = route.anchors
    span = crossing.span
    along = span.direction
    water_top, wet_sections = -np.inf, []
    for footprint, body in water:
        wet = footprint.intersection(crossing.footprint)
        if wet.area <= 1e-6:
            continue
        vertices, _ = body.mesh(source, wet)
        if not len(vertices):
            return None
        water_top = max(water_top, float(vertices[:, 2].max()))
        wet_sections.extend((vertices[:, :2] - span.origin) @ along)
    if not wet_sections:
        return None
    bottom = span.height(span.origin + anchors[[0, -1], None] * along)
    landing = max(bottom.max() + 0.16, water_top + SOFFIT_DEPTH_M + LANDING_CLEARANCE_M)
    elevations = np.array([bottom[0], landing, landing, bottom[-1]])
    if np.interp(wet_sections, anchors, elevations).min() < (
        water_top + SOFFIT_DEPTH_M + 0.05
    ):
        return None
    first = _flight(anchors[:2], elevations[:2])
    last = _flight(anchors[2:], elevations[2:])
    if first is None or last is None:
        return None
    projected = (shapely.get_coordinates(crossing.footprint) - span.origin) @ along
    cuts = np.r_[projected.min(), first[0], last[0], projected.max()]
    if np.any(np.diff(cuts) <= 0):
        return None
    return SteppedBridge(
        anchors, elevations, cuts, np.r_[first[1], last[1][1:]], route.ramp_flights
    )


def ramp_footprints(deck, steps):
    ranges = []
    for (start, end), marked in zip(
        steps.anchors.reshape(2, 2), steps.ramp_flights, strict=True
    ):
        if marked:
            risers = steps.stations[(steps.stations > start) & (steps.stations < end)]
            ranges.append(((start + risers[0]) / 2, (end + risers[-1]) / 2))
    if not ranges:
        return ()
    y0, y1 = deck.bounds[1::2]
    envelope = shapely.box(ranges[0][0], y0, ranges[-1][1], y1)
    left, right = y0, y1
    for gap in shapely.get_parts(envelope.difference(deck)):
        if gap.area <= 1e-10:
            continue
        near, far = gap.bounds[1::2]
        if near >= 0:
            right = min(right, near)
        elif far <= 0:
            left = max(left, far)
        else:
            return ()
    outer = max(-left, right) - RAMP_EDGE_MARGIN_M
    inner = outer - RAMP_STRIP_WIDTH_M
    if min(-left, right, inner) < STAIR_CLEAR_WIDTH_M / 2:
        return ()
    low, high = (inner, outer) if right >= -left else (-outer, -inner)
    return tuple(
        shapely.box(*np.round((start, low, end, high), 6)) for start, end in ranges
    )
