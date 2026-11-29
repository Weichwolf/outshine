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


@dataclass(frozen=True)
class SteppedBridge:
    anchors: np.ndarray
    heights: np.ndarray
    stations: np.ndarray
    treads: np.ndarray

    def elevation(self, station):
        return np.interp(station, self.anchors, self.heights)


def stepped_route(footprint, span, flights, landings, approaches, other_modes, water):
    if any(
        line.intersection(footprint).length > ROAD_WIDTH["path"] for line in other_modes
    ):
        return None
    evidence = footprint.buffer(OUTLINE_TOLERANCE_M)
    uphill = {}
    for flight in flights:
        if not evidence.covers(flight):
            continue
        for line in (flight, shapely.reverse(flight)):
            bank, crown = line.coords[0], line.coords[-1]
            if bank in approaches and not water.covers(shapely.Point(bank)):
                uphill.setdefault(crown, set()).add(bank)
    candidates = set()
    for landing, mode, _, _ in landings:
        if mode != "pedestrian" or not evidence.covers(landing):
            continue
        start, end = landing.coords[0], landing.coords[-1]
        if start not in uphill or end not in uphill:
            continue
        if len(uphill[start]) != 1 or len(uphill[end]) != 1:
            continue
        anchors = (next(iter(uphill[start])), start, end, next(iter(uphill[end])))
        if crosses_water(shapely.LineString(anchors), water):
            candidates.add(min(anchors, anchors[::-1]))
    if len(candidates) != 1:
        return None
    points = np.array(candidates.pop())
    projected = (points - span.origin) @ span.direction
    if projected[-1] < projected[0]:
        projected = projected[::-1].copy()
    if np.any(np.diff(projected) <= 0):
        return None
    return projected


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
    anchors = crossing.stair_anchors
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
    return SteppedBridge(anchors, elevations, cuts, np.r_[first[1], last[1][1:]])
