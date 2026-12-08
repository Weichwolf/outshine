"""Split a fork where one directed exit crosses its own approach."""

from dataclasses import dataclass, replace
from itertools import product

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import route_area

from .road_connection import spline_road_connection
from .road_deck_connection import (
    RoadFeeder,
    RoadSpanLayout,
    _span_deck_seat,
    plan_road_span,
)
from .road_forks import RoadFork, RoadForkExit

RAMP_RADIUS_M = 22.5
ALIGNMENT_ERROR_M = 0.025


@dataclass(frozen=True, slots=True)
class ReturningRoadFork:
    fork: RoadFork
    direct: RoadForkExit
    returning: RoadForkExit
    crossing: shapely.Point


def returning_road_fork(fork, exits):
    if len(exits) != 2 or any(exit.deck is None for exit in exits):
        return None
    hits = []
    for index, exit in enumerate(exits):
        shared = fork.inlet.axis.intersection(exit.axis)
        if shared.is_empty:
            continue
        if not isinstance(shared, shapely.Point):
            return None
        hits.append((index, shared))
    if len(hits) != 1:
        return None
    ((index, crossing),) = hits
    return ReturningRoadFork(fork, exits[1 - index], exits[index], crossing)


def course_sections(course, start, end):
    if end - start <= CONTACT_TOLERANCE_M:
        return ()
    trace = substring(course.axis, start, end)
    domain = trace.buffer(CONTACT_TOLERANCE_M, cap_style="flat")
    return tuple(
        (way, layer, piece)
        for way, layer, line in course.sections
        for piece in shapely.get_parts(line.intersection(domain))
        if piece.geom_type == "LineString" and piece.length > CONTACT_TOLERANCE_M
    )


def _point(axis, station):
    return np.asarray(axis.interpolate(station).coords[0])


def _direction(axis, station):
    return _point(axis, station + 0.2) - _point(axis, station - 0.2)


def _divert(axis, station, first, last, shift):
    if not 0 < first < station < last < axis.length:
        return None
    tangent = _direction(axis, station)
    offset = shift * tangent[::-1] * [1, -1] / np.linalg.norm(tangent)
    controls = np.array(
        [_point(axis, first), _point(axis, station) + offset, _point(axis, last)]
    )
    distances = np.r_[0, np.cumsum(np.linalg.norm(np.diff(controls, axis=0), axis=1))]
    curve = spline_road_connection(
        distances,
        controls,
        np.stack((_direction(axis, first), _direction(axis, last))),
        minimum_radius_m=RAMP_RADIUS_M,
        error_m=ALIGNMENT_ERROR_M,
    )
    if curve is None:
        return None
    return shapely.LineString(
        [
            *substring(axis, 0, first).coords,
            *curve.coords[1:],
            *substring(axis, last, axis.length).coords[1:],
        ]
    )


def _split_return(entry, branch, span, width):
    shared = entry.intersection(branch)
    crossings = [
        branch.project(point)
        for point in shapely.get_parts(shared)
        if point.geom_type == "Point"
        and point.distance(shapely.Point(branch.coords[0])) > width
    ]
    if len(crossings) != 1:
        return None
    crossing = crossings[0]
    knots = np.r_[
        0, np.cumsum(np.linalg.norm(np.diff(np.asarray(branch.coords), axis=0), axis=1))
    ]
    midpoints = (knots[1:] + knots[:-1]) / 2
    candidates = midpoints[
        (midpoints < crossing - 1.5 * RAMP_RADIUS_M)
        & (midpoints > crossing - 4 * RAMP_RADIUS_M)
    ]
    if not len(candidates):
        return None
    cut = float(candidates[-1])
    end = substring(branch, cut, branch.length)
    seat = _span_deck_seat(end, route_area(end, width), span, -1, width)
    if seat is None:
        return None
    return substring(branch, 0, cut), seat


def returning_fork_layouts(plan, port, width):
    fork, direct, returning = plan.fork, plan.direct, plan.returning
    inlet = substring(fork.inlet.axis, port, fork.inlet.axis.length)
    entry = shapely.LineString([*inlet.coords, *fork.stem.axis.coords[1:]])
    branch = returning.axis
    on_entry, on_branch = entry.project(plan.crossing), branch.project(plan.crossing)
    if plan.crossing.distance(entry) > CONTACT_TOLERANCE_M:
        return
    orientation = np.linalg.det(
        np.stack((_direction(entry, on_entry), _direction(branch, on_branch)))
    )
    if not orientation:
        return
    side = np.sign(orientation)
    outside = branch.difference(returning.deck.footprint)
    if not isinstance(outside, shapely.LineString):
        return
    deck_entry = branch.project(shapely.Point(outside.coords[-1]))
    retired = route_area(inlet, 2 * width)
    upstream = course_sections(fork.inlet, port, fork.inlet.axis.length)
    sources = frozenset(way for way, _, _ in upstream)

    entry_turns = (
        (4 * RAMP_RADIUS_M, 4 * RAMP_RADIUS_M),
        (4.25 * RAMP_RADIUS_M, 3.75 * RAMP_RADIUS_M),
    )
    for (back, ahead), factor, tail_factor in product(
        entry_turns, (6, 5, 4), (2.5, 3, 2)
    ):
        inlet_curve = _divert(
            entry,
            on_entry,
            max(width, on_entry - back),
            min(on_entry + ahead, entry.length - width),
            side * factor * width,
        )
        tail_curve = _divert(
            branch,
            on_branch,
            on_branch - 2.5 * RAMP_RADIUS_M,
            min(on_branch + 2 * RAMP_RADIUS_M, deck_entry - width),
            side * tail_factor * width,
        )
        if inlet_curve is None or tail_curve is None:
            continue
        split = _split_return(inlet_curve, tail_curve, returning.deck, width)
        if split is None:
            continue
        front, (tail, tail_area, contact) = split
        spine = shapely.LineString([*inlet_curve.coords, *direct.axis.coords[1:]])
        head = plan_road_span(
            spine,
            width,
            (inlet.length, 0),
            feeders=(RoadFeeder(front.reverse()),),
            deck_ends=(None, direct.deck),
        )
        if head is None:
            continue
        ground, seam = head.ground_edges
        head = replace(
            head,
            ground_edges=(ground,),
            span_seams=(seam,),
            cuts=head.cuts.union(retired),
            ground_sources=sources,
        )
        tail = RoadSpanLayout(
            (tail,), tail_area, (), (contact,), shapely.Polygon(), span_seams=(seam,)
        )
        yield head, tail, upstream
