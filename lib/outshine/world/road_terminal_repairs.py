"""Seat the independent carriageways of a shared viaduct on ground pavement."""

from collections import defaultdict
from dataclasses import replace
from itertools import chain

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.bridge_lane_layout import network_lane_paint
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_deck_connection import (
    PAVEMENT_SEAM_M,
    ground_port_stations,
    plan_road_span,
)
from outshine.architecture.transport.road_grades import carriageway_width
from outshine.architecture.transport.route_class import route_directions
from outshine.architecture.transport.viaducts import Viaduct
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import indexed_surface_elevations

from .road_connection_repairs import fit_road_connection


def _terminal_runs(source, decks, extent):
    carried = {
        id(axis): (axis, tags)
        for name, axis, tags in chain(source.features, source.viaduct_context)
        if name == "transportation"
        and axis.geom_type == "LineString"
        and tags.get("class") == "motorway"
        and tags.get("id")
        and tags.get("brunnel") == "bridge"
        and len(route_directions(tags)) == 1
    }
    if len(carried) < 2:
        return
    portals, _ = source.road_bridge_context
    seen = set()
    for deck in decks:
        if (
            not isinstance(deck, Viaduct)
            or deck.outline_id is None
            or deck.stack_spacing is not None
            or deck.shore_approaches
        ):
            continue
        roads = sorted(
            (carried[owner] for owner in deck.carriageways & carried.keys()),
            key=lambda row: (row[1]["id"], row[0].wkb),
        )
        if len({tags["id"] for _, tags in roads}) < 2:
            continue
        for axis, tags in roads:
            width = carriageway_width(tags)
            if width is None or tags.get("layer") != deck.outline_layer:
                continue
            direction = route_directions(tags)[0]
            for inward, inside in ((1, axis), (-1, axis.reverse())):
                mouth = inside.coords[0]
                approach = portals.get((deck.outline_layer, tuple(np.round(mouth, 6))))
                if (
                    approach is None
                    or approach.road is None
                    or not (approach.entry if inward == direction else approach.exit)
                    or abs(approach.road.width - width) > CONTACT_TOLERANCE_M
                    or not extent.covers(shapely.Point(mouth))
                ):
                    continue
                seats = [
                    (
                        min(inside.project(shapely.Point(xy)) for xy in part.coords),
                        part.length,
                    )
                    for part in shapely.get_parts(inside.intersection(deck.pavement))
                    if part.geom_type == "LineString" and part.length >= 2 * width
                ]
                if not seats:
                    continue
                entry, run = min(seats)
                key = deck.outline_id, deck.outline_layer, tags["id"], mouth
                if entry <= width and key not in seen:
                    seen.add(key)
                    yield (
                        deck,
                        tags,
                        width,
                        substring(inside, 0, entry + min(run / 2, 2 * width)),
                        approach,
                    )


def _owned_ground(approach, lead):
    reach = lead.buffer(CONTACT_TOLERANCE_M)
    sections = tuple(
        (row.source, 0, part)
        for row in approach.sources
        if isinstance(row.source, int)
        for part in shapely.get_parts(row.axis.intersection(reach))
        if part.geom_type == "LineString" and part.length > CONTACT_TOLERANCE_M
    )
    covered = shapely.union_all([line for _, _, line in sections])
    if (
        lead.difference(covered.buffer(CONTACT_TOLERANCE_M)).length
        > CONTACT_TOLERANCE_M
    ):
        return ()
    return sections


def _terminal_layouts(deck, width, seat, approach, pavement):
    main = approach.road
    ground = main.axis.reverse()
    if shapely.Point(ground.coords[-1]).distance(shapely.Point(seat.coords[0])) > (
        CONTACT_TOLERANCE_M
    ):
        return
    for station in ground_port_stations(ground, width, pavement, main.grade)[:6]:
        lead = substring(ground, station, ground.length)
        axis = shapely.LineString([*lead.coords, *seat.coords[1:]])
        layout = plan_road_span(axis, width, (lead.length, 0), deck_ends=(None, deck))
        if layout is None:
            continue
        if not (sections := _owned_ground(approach, lead)):
            continue
        yield (
            replace(layout, ground_sources=frozenset(way for way, _, _ in sections)),
            sections,
        )


def _paired_terminals(runs):
    by_run = defaultdict(list)
    for run in runs:
        axis = run[-1].road.axis
        by_run[shapely.normalize(axis).wkb].append(run)
    for candidates in by_run.values():
        if len(candidates) != 2:
            continue
        (deck, tags, width, seat, approach), (other, _, w, end, far) = candidates
        if (
            deck is other
            or width != w
            or approach.junction
            or far.junction
            or not approach.road.axis.equals_exact(
                far.road.axis.reverse(), CONTACT_TOLERANCE_M
            )
            or not ((approach.exit and far.entry) or (approach.entry and far.exit))
        ):
            continue
        main = approach.road.axis
        axis = shapely.LineString(
            [*seat.reverse().coords, *main.coords[1:], *end.coords[1:]]
        )
        layout = plan_road_span(axis, width, (0, 0), deck_ends=(deck, other))
        if layout is None or not (sections := _owned_ground(approach, main)):
            continue
        yield (
            tags,
            replace(
                layout,
                cuts=main.buffer(width, cap_style="flat", join_style="mitre"),
                ground_sources=frozenset(way for way, _, _ in sections),
            ),
            sections,
        )


def _pavement_reaches_deck(axis, deck, contact, elevation):
    coords = np.asarray(axis.coords)
    end, next_point = min(
        (coords[:2], coords[-1:-3:-1]),
        key=lambda side: contact.edge.distance(shapely.Point(side[0])),
    )
    outward = next_point - end
    outward *= 0.001 / np.linalg.norm(outward)
    points = shapely.get_coordinates(
        shapely.line_interpolate_point(
            contact.edge, np.linspace(0.05, 0.95, 25), normalized=True
        )
    )
    expected = deck.height(points)
    adjacent = elevation(points + outward, ceiling=expected + PAVEMENT_SEAM_M)
    return np.allclose(adjacent, expected, rtol=0, atol=PAVEMENT_SEAM_M)


def _terminal_priority(run, source):
    deck, tags, width, seat, approach = run
    at = shapely.get_coordinates(approach.road.axis.interpolate(width))
    rise = abs(deck.height([seat.coords[0]])[0] - source.height(at)[0])
    return -rise, deck.outline_id, tags["id"], seat.coords[0]


def road_terminal_repairs(source, world, radius):
    if not hasattr(source, "road_terrain") or not world.architecture.viaducts:
        return
    extent = shapely.box(-radius, -radius, radius, radius)
    runs = tuple(_terminal_runs(source, world.architecture.viaducts, extent))
    if not runs:
        return
    pavement = Mesh(*world.ground_pavement("road"))
    if not len(pavement.triangles):
        return
    elevation = indexed_surface_elevations((pavement.vertices, pavement.triangles))
    visible = indexed_surface_elevations(world["road"])
    occupied = shapely.union_all(world.architecture.building_footprints)
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    previous = tuple(road.footprint for road in world.architecture.bridge_networks)

    def fit(layout, tags, sections):
        nonlocal previous
        if not extent.covers(layout.footprint) or any(
            area.intersection(layout.footprint).area > CONTACT_TOLERANCE_M**2
            for area in previous
        ):
            return None
        repair = fit_road_connection(
            source, world, layout, tags, ground, pavement, elevation, occupied
        )
        if repair is None:
            return None
        previous = (*previous, layout.footprint)
        road = repair.connection.road
        paint = network_lane_paint(
            [(road.axes[0], tags, carriageway_width(tags))], road.footprint
        )
        return replace(
            repair,
            connection=replace(
                repair.connection,
                road=replace(road, lane_dividers=paint),
                replaced_source_sections=sections,
            ),
        )

    for tags, layout, sections in _paired_terminals(runs):
        if all(
            _pavement_reaches_deck(layout.axes[0], deck, contact, visible)
            for deck, contact in layout.deck_joins
        ):
            continue
        if repair := fit(layout, tags, sections):
            yield repair
    for deck, tags, width, seat, approach in sorted(
        runs, key=lambda run: _terminal_priority(run, source)
    ):
        for layout, sections in _terminal_layouts(
            deck, width, seat, approach, pavement
        ):
            ((_, contact),) = layout.deck_joins
            if _pavement_reaches_deck(layout.axes[0], deck, contact, visible):
                break
            if repair := fit(layout, tags, sections):
                yield repair
                break
