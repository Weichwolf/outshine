from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import split

from outshine.geometry.polygons import polygonal_area

from .bridge_lane_layout import network_lane_paint
from .bus_lane_contacts import (
    connected_bus_lanes,
    directed_bus_routes,
    mapped_bus_lanes,
)
from .deck_grades import terminal_deck_grade
from .road_grades import GRADE_LIMITS

SEAM_TOLERANCE_M = 2e-6
MAX_SEAT_OVERHANG_M = 0.5
SEAT_SHOULDER_M = 0.30


def _plain_deck(deck):
    return (
        deck.outline_id is not None
        and not deck.pavement.is_empty
        and not deck.prescribed_profile
        and not deck.steel_truss
        and not deck.tracks
        and not deck.stayed_spans
        and not deck.shore_approaches
        and deck.stack_spacing is None
        and deck.deck_grade is None
    )


def _seam_candidates(overlap, upstream, downstream):
    box = shapely.get_coordinates(overlap.minimum_rotated_rectangle)
    edges = np.diff(box, axis=0)
    lengths = np.linalg.norm(edges, axis=1)
    if not lengths.min() or lengths.max() < 2 * lengths.min():
        return
    tangent = edges[lengths.argmax()] / lengths.max()
    direction = tangent[::-1] * [-1, 1]
    centres = shapely.get_coordinates(
        shapely.point_on_surface([upstream.footprint, downstream.footprint])
    )
    if (centres[1] - centres[0]) @ direction < 0:
        direction = -direction
    centre = shapely.get_coordinates(overlap.centroid)[0]
    positions = (shapely.get_coordinates(overlap) - centre) @ direction
    reach = upstream.length + downstream.length + lengths.max()
    offsets = np.linspace(positions.min(), positions.max(), 13)[1:-1]
    for offset in sorted(offsets, key=lambda station: (abs(station), station)):
        origin = centre + offset * direction
        yield (
            origin,
            direction,
            shapely.LineString([origin - reach * tangent, origin + reach * tangent]),
        )


def _connects_lanes(cut, overlap, decks, lanes):
    directions = []
    crossings = []
    first, second = (deck.pavement for deck in decks)
    for lane in lanes:
        axis, width = lane.axis, lane.width
        crossing = cut.intersection(lane.strip)
        if (
            crossing.geom_type != "LineString"
            or crossing.length < width - SEAM_TOLERANCE_M
            or not overlap.covers(crossing)
        ):
            return False
        hit = cut.intersection(axis)
        if hit.geom_type != "Point" or hit.is_empty:
            return False
        station = axis.project(hit)
        if not width / 2 < station < axis.length - width / 2:
            return False
        before, after = (
            axis.interpolate(station + side * width / 2) for side in (-1, 1)
        )
        if first.covers(before) and second.covers(after):
            directions.append(1)
        elif second.covers(before) and first.covers(after):
            directions.append(-1)
        else:
            return False
        crossings.append(crossing)
    return (
        sorted(directions) == [-1, 1]
        and crossings[0].intersection(crossings[1]).length <= SEAM_TOLERANCE_M
    )


def _retained_deck(footprint, cut, origin, direction):
    return shapely.union_all(
        [
            part
            for part in split(footprint, cut).geoms
            if (shapely.get_coordinates(part.representative_point())[0] - origin)
            @ direction
            > 0
        ]
    )


def _transition(upstream, downstream, footprint, origin, direction, width, blocked):
    points = shapely.get_coordinates(footprint) - origin
    lateral = direction[::-1] * [-1, 1]
    sides = points @ lateral
    ends = origin + (max(abs(sides)) + width) * np.array([-lateral, lateral])
    lift = (downstream.height(origin) - upstream.height(origin)).item()
    locked = shapely.union_all(
        [blocked, *upstream.guard_contacts, *(walk for _, walk in upstream.walks)]
    )
    for lengths in (6, 8, 10, 12, 16, 20, 24):
        reach = lengths * width
        if reach >= -(points @ direction).min():
            break
        band = footprint.intersection(
            shapely.Polygon([*ends, *(ends - reach * direction)[::-1]])
        )
        if locked.intersects(band):
            break
        side = (shapely.get_coordinates(band) - origin) @ lateral
        profile = terminal_deck_grade(
            origin,
            direction,
            upstream.gradient,
            downstream.gradient,
            lift,
            reach,
            (side.min(), side.max()),
            GRADE_LIMITS["busway"],
        )
        if profile is not None:
            return profile
    return None


def _seat_paint(lanes, seam, width):
    contact = seam.buffer(width / 2, cap_style="flat")
    areas, markings = [], []
    for lane in lanes:
        if lane.paint_tags is None:
            continue
        area = contact.intersection(lane.strip)
        paint = network_lane_paint(
            [(lane.axis, lane.paint_tags, lane.width)],
            area,
            edge_lines=True,
        )
        if paint is not None and not paint.is_empty:
            areas.append(area)
            markings.append(paint)
    return shapely.union_all(areas), shapely.union_all(markings)


def _joined_deck(deck, footprint, asphalt, seam, lanes, repainted, **changes):
    pavement = polygonal_area(deck.pavement.union(asphalt).intersection(footprint))
    original = deck.footprint if deck.uncut_footprint is None else deck.uncut_footprint
    paint_area, paint = repainted
    old_paint = deck.road_paint
    if not paint.is_empty:
        old_paint = (
            paint
            if old_paint is None
            else old_paint.difference(paint_area).union(paint)
        )
    return replace(
        deck,
        footprint=footprint,
        pavement=pavement,
        carriageways=deck.carriageways.union(*(lane.owners for lane in lanes)),
        uncut_footprint=original,
        road_paint=(
            old_paint.intersection(footprint) if old_paint is not None else None
        ),
        guard_contacts=(*deck.guard_contacts, seam),
        **changes,
    )


def _join_pair(decks, lanes, seams, blocked, columns, fits_extension):
    upstream, downstream = decks
    asphalt = shapely.union_all([lane.strip for lane in lanes])
    supports = tuple(tuple(columns(deck)) for deck in decks)
    original = upstream.footprint.union(downstream.footprint)
    width = min(lane.width for lane in lanes)
    for origin, direction, cut, seam, first, second in seams:
        if not _connects_lanes(cut, seam.buffer(SEAM_TOLERANCE_M), decks, lanes):
            continue
        repaired = first.union(second).buffer(SEAM_TOLERANCE_M)
        if (
            first.is_empty
            or second.is_empty
            or not repaired.covers(asphalt.intersection(original))
            or any(
                not retained.covers(column)
                for retained, seats in zip((first, second), supports, strict=True)
                for _, column in seats
            )
            or any(
                not retained.covers(walk) or asphalt.intersection(walk).area > 1e-6
                for deck, retained in zip(decks, (first, second), strict=True)
                for _, walk in deck.walks
                if not walk.is_empty
            )
        ):
            continue
        profile = _transition(
            upstream, downstream, first, origin, direction, width, blocked
        )
        if profile is None:
            continue
        repainted = (
            _seat_paint(lanes, seam, width)
            if fits_extension is not None
            else (shapely.Polygon(), shapely.Polygon())
        )
        revised = (
            _joined_deck(
                upstream,
                first,
                asphalt,
                seam,
                lanes,
                repainted,
                deck_grade=profile,
                road_layer=downstream.carriageway_layer,
            ),
            _joined_deck(downstream, second, asphalt, seam, lanes, repainted),
        )
        if fits_extension is None:
            return revised
        if all(
            fits_extension(deck, deck.footprint.difference(previous.footprint))
            for deck, previous in zip(revised, decks, strict=True)
        ):
            return revised
    return None


def _overlap_seams(decks, overlap):
    upstream, downstream = decks
    for origin, direction, cut in _seam_candidates(overlap, upstream, downstream):
        yield (
            origin,
            direction,
            cut,
            overlap.intersection(cut),
            _retained_deck(upstream.footprint, cut, origin, -direction),
            _retained_deck(downstream.footprint, cut, origin, direction),
        )


def _seat_seams(decks, lanes, endpoints, blocked):
    centre = endpoints.mean(axis=0)
    tangent = endpoints[1] - endpoints[0]
    cross = np.linalg.norm(tangent)
    width = min(lane.width for lane in lanes)
    if not width <= cross <= 3 * width:
        return
    tangent /= cross
    direction = tangent[::-1] * [-1, 1]
    centres = shapely.get_coordinates(
        shapely.point_on_surface([deck.footprint for deck in decks])
    )
    if (centres[1] - centres[0]) @ direction < 0:
        direction = -direction
    reach = width / 2

    def band(start, end, left, right):
        return shapely.Polygon(
            [
                centre + along * direction + across * tangent
                for along, across in (
                    (start, left),
                    (start, right),
                    (end, right),
                    (end, left),
                )
            ]
        )

    scope = band(-reach, reach, -cross, cross)
    asphalt = shapely.union_all([lane.strip.intersection(scope) for lane in lanes])
    lateral = (shapely.get_coordinates(asphalt) - centre) @ tangent
    limits = lateral.min() - SEAT_SHOULDER_M, lateral.max() + SEAT_SHOULDER_M
    grown = [deck.footprint.buffer(MAX_SEAT_OVERHANG_M) for deck in decks]
    for shift in (0, -width / 16, width / 16, -width / 8, width / 8):
        first, second = band(-reach, shift, *limits), band(shift, reach, *limits)
        if not grown[0].covers(first) or not grown[1].covers(second):
            continue
        addition = first.union(second).difference(
            decks[0].footprint.union(decks[1].footprint)
        )
        if blocked.intersects(addition):
            continue
        origin = centre + shift * direction
        seam = shapely.LineString([origin + limit * tangent for limit in limits])
        extension = sum(deck.length for deck in decks) + cross
        cut = shapely.LineString(
            [origin - extension * tangent, origin + extension * tangent]
        )
        yield (
            origin,
            direction,
            cut,
            seam,
            _retained_deck(decks[0].footprint, cut, origin, -direction).union(first),
            _retained_deck(decks[1].footprint, cut, origin, direction).union(second),
        )


def _third_decks(decks, outlines, i, j, margin=0):
    area = decks[i].footprint
    if margin:
        area = area.union(decks[j].footprint).buffer(margin)
    return shapely.union_all(
        [decks[k].footprint for k in outlines.query(area) if k not in (i, j)]
    )


def _join_short_seats(decks, axes, buses, columns, fits_extension):
    outlines = shapely.STRtree([deck.footprint for deck in decks])
    for i, upstream in enumerate(decks):
        layer = upstream.carriageway_layer
        if not _plain_deck(upstream) or upstream.carriageway_uses != {
            ("busway", layer)
        }:
            continue
        for j in sorted(
            outlines.query(
                upstream.footprint, "dwithin", distance=2 * MAX_SEAT_OVERHANG_M
            )
        ):
            downstream = decks[j]
            if (
                i == j
                or not _plain_deck(downstream)
                or downstream.carriageway_layer != layer
                or downstream.carriageway_uses != upstream.carriageway_uses
            ):
                continue
            local = upstream.footprint.buffer(2 * MAX_SEAT_OVERHANG_M).intersection(
                downstream.footprint.buffer(2 * MAX_SEAT_OVERHANG_M)
            )
            lanes, endpoints = connected_bus_lanes(
                (buses[k] for k in axes.query(local, "intersects")), layer, local
            )
            if len(lanes) != 2:
                continue
            adjacent = upstream, downstream
            blocked = _third_decks(decks, outlines, i, j, 2 * MAX_SEAT_OVERHANG_M)
            pair = _join_pair(
                adjacent,
                lanes,
                _seat_seams(adjacent, lanes, endpoints, blocked),
                blocked,
                columns,
                fits_extension,
            )
            if pair is not None:
                decks[i], decks[j] = pair
                break


def join_bus_decks(decks, routes, columns, fits_extension=None):
    buses = tuple(directed_bus_routes(routes))
    if not buses or len(decks) < 2:
        return decks
    axes = shapely.STRtree([axis for axis, _, _ in buses])
    outlines = shapely.STRtree([deck.footprint for deck in decks])
    accepted = list(decks)
    for i, upstream in enumerate(decks):
        if not _plain_deck(upstream) or accepted[i] is not upstream:
            continue
        for j in sorted(outlines.query(upstream.footprint, predicate="intersects")):
            downstream = accepted[j]
            if (
                i == j
                or downstream is not decks[j]
                or not _plain_deck(downstream)
                or upstream.outline_layer == downstream.outline_layer
                or upstream.carriageway_uses != {("busway", downstream.outline_layer)}
            ):
                continue
            overlap = polygonal_area(
                upstream.footprint.intersection(downstream.footprint)
            )
            if overlap.is_empty:
                continue
            lanes = mapped_bus_lanes(
                (buses[k] for k in axes.query(overlap, "intersects")),
                downstream.outline_layer,
            )
            if not lanes:
                continue
            blocked = _third_decks(decks, outlines, i, j)
            adjacent = upstream, downstream
            pair = _join_pair(
                adjacent,
                lanes,
                _overlap_seams(adjacent, overlap),
                blocked,
                columns,
                None,
            )
            if pair is not None:
                accepted[i], accepted[j] = pair
                break
    if fits_extension is not None:
        _join_short_seats(accepted, axes, buses, columns, fits_extension)
    return accepted
