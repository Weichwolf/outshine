from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import split

from outshine.geometry.polygons import polygonal_area
from outshine.terrain.ground_surface import route_area

from .deck_grades import terminal_deck_grade
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_class import route_directions

SEAM_TOLERANCE_M = 2e-6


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


def _connects_lanes(cut, overlap, decks, rows):
    directions = []
    crossings = []
    first, second = (deck.pavement for deck in decks)
    for axis, tags, strip, width in rows:
        crossing = cut.intersection(strip)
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
            directions.append(route_directions(tags)[0])
        elif second.covers(before) and first.covers(after):
            directions.append(-route_directions(tags)[0])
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
    for lengths in (6, 8, 10, 12, 16):
        reach = lengths * width
        if reach >= -(points @ direction).min():
            break
        band = footprint.intersection(
            shapely.Polygon([*ends, *(ends - reach * direction)[::-1]])
        )
        if blocked.intersects(band):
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


def _joined_deck(deck, footprint, lanes, seam, rows, **changes):
    pavement = polygonal_area(deck.pavement.union(lanes).intersection(footprint))
    return replace(
        deck,
        footprint=footprint,
        pavement=pavement,
        carriageways=deck.carriageways | {id(axis) for axis, *_ in rows},
        uncut_footprint=deck.footprint,
        road_paint=(
            deck.road_paint.intersection(footprint)
            if deck.road_paint is not None
            else None
        ),
        guard_contacts=(seam,),
        **changes,
    )


def _join_pair(upstream, downstream, rows, overlap, blocked, columns):
    lanes = shapely.union_all([strip for _, _, strip, _ in rows])
    decks = upstream, downstream
    supports = tuple(tuple(columns(deck)) for deck in decks)
    carried = lanes.intersection(upstream.footprint.union(downstream.footprint))
    width = min(width for *_, width in rows)
    overlap_buffer = overlap.buffer(SEAM_TOLERANCE_M)
    for origin, direction, cut in _seam_candidates(overlap, upstream, downstream):
        if not _connects_lanes(cut, overlap_buffer, decks, rows):
            continue
        first = _retained_deck(upstream.footprint, cut, origin, -direction)
        second = _retained_deck(downstream.footprint, cut, origin, direction)
        if (
            first.is_empty
            or second.is_empty
            or not first.union(second).buffer(SEAM_TOLERANCE_M).covers(carried)
            or any(
                not retained.covers(column)
                for retained, seats in zip((first, second), supports, strict=True)
                for _, column in seats
            )
            or any(
                not retained.covers(walk) or lanes.intersection(walk).area > 1e-6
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
        seam = overlap.intersection(cut)
        return (
            _joined_deck(
                upstream,
                first,
                lanes,
                seam,
                rows,
                deck_grade=profile,
                road_layer=downstream.outline_layer,
            ),
            _joined_deck(downstream, second, lanes, seam, rows),
        )
    return None


def join_bus_decks(decks, routes, columns):
    buses = [
        (axis, tags)
        for axis, tags in routes
        if tags.get("class") == "busway"
        and axis.geom_type == "LineString"
        and tags.get("id") is not None
    ]
    if not buses or len(decks) < 2:
        return decks
    axes = shapely.STRtree([axis for axis, _ in buses])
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
            rows = {}
            for k in axes.query(overlap, predicate="intersects"):
                axis, tags = buses[k]
                if (
                    tags.get("layer", 1) == downstream.outline_layer
                    and len(route_directions(tags)) == 1
                    and axis.is_simple
                ):
                    width = carriageway_width(tags)
                    rows[tags["id"], axis.wkb] = (
                        axis,
                        tags,
                        route_area(axis, width),
                        width,
                    )
            if len(rows) != 2 or len({key[0] for key in rows}) != 2:
                continue
            blocked = shapely.union_all(
                [
                    decks[k].footprint
                    for k in outlines.query(upstream.footprint)
                    if k not in (i, j)
                ]
            )
            pair = _join_pair(
                upstream, downstream, tuple(rows.values()), overlap, blocked, columns
            )
            if pair is not None:
                accepted[i], accepted[j] = pair
                break
    return accepted
