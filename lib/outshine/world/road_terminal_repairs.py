"""Seat the independent carriageways of a shared viaduct on ground pavement."""

from collections import defaultdict
from dataclasses import replace
from itertools import chain

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.bridge_approaches import mapped_bridge_fork_courses
from outshine.architecture.transport.bridge_lane_layout import network_lane_paint
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_connection import spline_road_connection
from outshine.architecture.transport.road_deck_connection import (
    PAVEMENT_SEAM_M,
    RoadFeeder,
    ground_port_combinations,
    ground_port_stations,
    plan_road_span,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS, carriageway_width
from outshine.architecture.transport.road_terminals import (
    mapped_road_terminals,
    mapped_terminal_junctions,
)
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    GroundRouteReplacement,
    indexed_surface_elevations,
    route_area,
)

from .road_connection_repairs import crosses_above_road_span, fit_road_connection


def _shift_fork_arm(axis, offset):
    if offset == 0:
        return axis
    ends = np.asarray(axis.coords)
    tangents = np.array([ends[1] - ends[0], ends[-1] - ends[-2]])
    inset = np.minimum(1.0, 0.5 * np.linalg.norm(tangents, axis=1))
    start, finish = inset[0], axis.length - inset[1]
    length = finish - start
    if length <= PAVEMENT_SEAM_M:
        return None
    stations = np.r_[start, np.arange(start + 5.0, finish - 2.0, 5.0), finish]
    points = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
    along = ends[-1] - ends[0]
    normal = along[::-1] * [1, -1] / np.linalg.norm(along)
    phase = np.sin(np.pi * (stations - start) / length)
    points[1:-1] += (phase[1:-1] ** 2 * offset)[:, None] * normal
    shifted = spline_road_connection(
        stations,
        points,
        tangents,
        minimum_radius_m=20.0,
        error_m=0.015,
    )
    if shifted is None:
        return None
    return shapely.LineString([axis.coords[0], *shifted.coords, axis.coords[-1]])


def _ground_fork_layouts(stem, tags, arms, deck, pavement):
    width = carriageway_width(tags)
    widths = tuple(carriageway_width(row) for _, row in arms)
    if width is None or widths[0] != width or widths[1] is None:
        return
    seats = [
        part
        for part in shapely.get_parts(stem.intersection(deck.pavement))
        if part.geom_type == "LineString" and part.length >= 2 * width
    ]
    if len(seats) != 1:
        return
    (seat,) = seats
    distances = shapely.line_locate_point(stem, shapely.points(seat.coords))
    start = float(distances.min())
    stem = substring(stem, 0, start + min(2 * width, seat.length / 2))
    grade = GRADE_LIMITS[tags["class"]]
    reversed_arms = tuple(axis.reverse() for axis, _ in arms)
    choices = tuple(
        tuple(
            sorted(ground_port_stations(axis, size, pavement, grade, refine_start=True))
        )
        for axis, size in zip(reversed_arms, widths, strict=True)
    )
    owners = frozenset(row["id"] for _, row in arms)
    for stations in ground_port_combinations(choices, 4):
        leads = tuple(
            substring(axis, station, axis.length)
            for axis, station in zip(reversed_arms, stations, strict=True)
        )
        sections = tuple(
            (row["id"], 0, lead) for (_, row), lead in zip(arms, leads, strict=True)
        ) + ((tags["id"], deck.outline_layer, substring(stem, 0, start)),)
        for offset in (0.0, 0.5, -0.5):
            main = _shift_fork_arm(leads[0], offset)
            if main is None:
                continue
            axis = shapely.LineString([*main.coords, *stem.coords[1:]])
            layout = plan_road_span(
                axis,
                width,
                (main.length, 0.0),
                feeders=(RoadFeeder(leads[1], 0.0, width=widths[1]),),
                deck_ends=(None, deck),
            )
            if layout is not None and all(
                shapely.difference(
                    edge, layout.footprint.boundary.buffer(CONTACT_TOLERANCE_M)
                ).length
                <= CONTACT_TOLERANCE_M
                for edge in layout.ground_edges
            ):
                yield (
                    replace(layout, cuts=layout.footprint, ground_sources=owners),
                    sections,
                )


def road_ground_fork_repairs(source, world, radius):
    graph = getattr(source, "road_bridge_graph", None)
    if graph is None or not hasattr(source, "road_terrain"):
        return
    gaps = {gap.source_way for gap in world.architecture.road_deck_end_gaps}
    if not gaps:
        return
    owners = defaultdict(set)
    for name, axis, props in chain(source.features, source.viaduct_context):
        if name == "transportation" and props.get("id") in gaps:
            owners[props["id"]].add(id(axis))
    pavement = Mesh(*world.ground_pavement("road"))
    if not len(pavement.triangles):
        return
    elevation = indexed_surface_elevations((pavement.vertices, pavement.triangles))
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    extent = shapely.box(-radius, -radius, radius, radius)
    occupied = shapely.union_all(world.architecture.building_footprints)
    for fork, ((stem, tags), *arms) in mapped_bridge_fork_courses(graph, source.metric):
        owner = tags["id"]
        width = carriageway_width(tags)
        if owner not in gaps or width is None:
            continue
        layer = fork.structure.domain[1]
        decks = [
            deck
            for deck in world.architecture.viaducts
            if deck.outline_layer == layer
            and deck.outline_id is not None
            and deck.carriageways.intersection(owners[owner])
            and stem.intersection(deck.pavement).length >= 2 * width
        ]
        if len(decks) != 1:
            continue
        (deck,) = decks
        arms.sort(key=lambda row: (-(carriageway_width(row[1]) or 0), row[1]["id"]))
        for layout, sections in _ground_fork_layouts(stem, tags, arms, deck, pavement):
            if not extent.covers(layout.footprint):
                continue
            repair = fit_road_connection(
                source, world, layout, tags, ground, pavement, elevation, occupied
            )
            if repair is None:
                continue
            connection = repair.connection
            road = connection.road
            yield replace(
                repair,
                connection=replace(
                    connection,
                    road=replace(
                        road,
                        ground_replacements=tuple(
                            GroundRouteReplacement(way, axis)
                            for way, level, axis in sections
                            if level == 0
                        ),
                        lane_dividers=network_lane_paint(
                            [(road.axes[0], tags, width)], road.footprint
                        ),
                    ),
                    replaced_source_sections=sections,
                ),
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


def _terminal_layouts(deck, width, seat, approach, pavement, *, refine_farthest=False):
    main = approach.road
    ground = main.axis.reverse()
    if shapely.Point(ground.coords[-1]).distance(shapely.Point(seat.coords[0])) > (
        CONTACT_TOLERANCE_M
    ):
        return
    stations = ground_port_stations(
        ground, width, pavement, main.grade, refine_start=refine_farthest
    )
    for station in stations[:6]:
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
        axis = run.approach.road.axis
        by_run[shapely.normalize(axis).wkb].append(run)
    for candidates in by_run.values():
        if len(candidates) != 2:
            continue
        first, second = candidates
        if not (first.shared and second.shared):
            continue
        deck, other = first.deck, second.deck
        approach, far = first.approach, second.approach
        width = first.width
        if (
            deck is other
            or width != second.width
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
            [*first.seat.reverse().coords, *main.coords[1:], *second.seat.coords[1:]]
        )
        layout = plan_road_span(axis, width, (0, 0), deck_ends=(deck, other))
        if layout is None or not (sections := _owned_ground(approach, main)):
            continue
        yield (
            first.tags,
            replace(
                layout,
                cuts=main.buffer(width, cap_style="flat", join_style="mitre"),
                ground_sources=frozenset(way for way, _, _ in sections),
            ),
            (*sections, *first.replaced_deck_sections, *second.replaced_deck_sections),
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


def _junction_layouts(junction, pavement):
    main, branch, trunk = junction.main, junction.branch, junction.trunk
    lead, approach = main.approach.road.axis, branch.approach.road.axis
    main_sections = _owned_ground(main.approach, lead)
    branch_sections = _owned_ground(branch.approach, approach)
    if not main_sections or not branch_sections:
        return
    ground = trunk.axis if main.toward_deck else trunk.axis.reverse()
    if shapely.Point(ground.coords[-1]).distance(shapely.Point(lead.coords[-1])) > (
        CONTACT_TOLERANCE_M
    ):
        return
    side = shapely.LineString([*branch.seat.reverse().coords, *approach.coords[1:]])
    for station in ground_port_stations(
        ground, main.width, pavement, main.approach.road.grade
    )[:6]:
        tail = substring(ground, station, ground.length).reverse()
        axis = shapely.LineString(
            [*main.seat.reverse().coords, *lead.coords[1:], *tail.coords[1:]]
        )
        layout = plan_road_span(
            axis,
            main.width,
            (0, tail.length),
            feeders=(RoadFeeder(side, deck=branch.deck, width=branch.width),),
            deck_ends=(main.deck, None),
        )
        if layout is None:
            continue
        (_, first), (_, second) = layout.deck_joins
        if main.deck is branch.deck and (
            first.pavement.intersection(second.pavement).area > CONTACT_TOLERANCE_M**2
        ):
            continue
        reach = tail.buffer(CONTACT_TOLERANCE_M)
        sections = (
            *main_sections,
            *branch_sections,
            *main.replaced_deck_sections,
            *branch.replaced_deck_sections,
            *(
                (way, layer, part)
                for way, layer, line in trunk.sections
                for part in shapely.get_parts(line.intersection(reach))
                if part.geom_type == "LineString" and part.length > CONTACT_TOLERANCE_M
            ),
        )
        cuts = layout.cuts.union(route_area(lead, 2 * main.width)).union(
            route_area(approach, 2 * branch.width)
        )
        yield (
            replace(
                layout,
                cuts=cuts,
                ground_sources=frozenset(
                    way for way, layer, _ in sections if layer == 0
                ),
            ),
            sections,
        )


def _terminal_priority(run, source):
    deck, tags, width, seat, approach = (
        run.deck,
        run.tags,
        run.width,
        run.seat,
        run.approach,
    )
    at = shapely.get_coordinates(approach.road.axis.interpolate(width))
    rise = abs(deck.height([seat.coords[0]])[0] - source.height(at)[0])
    return -rise, deck.outline_id, tags["id"], seat.coords[0]


def road_terminal_repairs(source, world, radius, *, reserved=(), crossings_only=False):
    if not hasattr(source, "road_terrain") or not world.architecture.viaducts:
        return
    networks = world.architecture.bridge_networks
    if crossings_only and not networks:
        return
    extent = shapely.box(-radius, -radius, radius, radius)
    runs = tuple(
        mapped_road_terminals(
            source,
            world.architecture.viaducts,
            extent,
            include_interrupted=crossings_only,
        )
    )
    if not runs:
        return
    pavement = Mesh(*world.ground_pavement("road"))
    if not len(pavement.triangles):
        return
    elevation = indexed_surface_elevations((pavement.vertices, pavement.triangles))
    visible = indexed_surface_elevations(world["road"])
    occupied = shapely.union_all(world.architecture.building_footprints)
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    accepted = tuple(item.connection.road.footprint for item in reserved)

    def fit(layout, tags, sections, *, retire_ground=False):
        nonlocal accepted
        if not extent.covers(layout.footprint) or any(
            area.intersection(layout.footprint).area > CONTACT_TOLERANCE_M**2
            for area in accepted
        ):
            return None
        crossings = tuple(
            road
            for road in networks
            if road.footprint.intersection(layout.footprint).area
            > CONTACT_TOLERANCE_M**2
        )
        if bool(crossings) != crossings_only:
            return None
        if any(
            not crosses_above_road_span(road, layout, tags.get("layer", 1))
            for road in crossings
        ):
            return None
        repair = fit_road_connection(
            source, world, layout, tags, ground, pavement, elevation, occupied
        )
        if repair is None:
            return None
        accepted = (*accepted, layout.footprint)
        road = repair.connection.road
        paint = network_lane_paint(
            [(road.axes[0], tags, carriageway_width(tags))], road.footprint
        )
        replacements = (
            tuple(
                GroundRouteReplacement(way, axis)
                for way, layer, axis in sections
                if layer == 0
            )
            if retire_ground
            else ()
        )
        return replace(
            repair,
            connection=replace(
                repair.connection,
                road=replace(
                    road, lane_dividers=paint, ground_replacements=replacements
                ),
                replaced_source_sections=sections,
            ),
        )

    ordinary_runs = tuple(run for run in runs if not run.intervening_ground)
    for tags, layout, sections in _paired_terminals(ordinary_runs):
        if all(
            _pavement_reaches_deck(layout.axes[0], deck, contact, visible)
            for deck, contact in layout.deck_joins
        ):
            continue
        if repair := fit(layout, tags, sections):
            yield repair
    graph = getattr(source, "road_bridge_graph", None)
    if graph is not None:
        for junction in mapped_terminal_junctions(ordinary_runs, graph, source.metric):
            for layout, sections in _junction_layouts(junction, pavement):
                if all(
                    _pavement_reaches_deck(axis, deck, contact, visible)
                    for axis, (deck, contact) in zip(
                        layout.axes, layout.deck_joins, strict=True
                    )
                ):
                    break
                if repair := fit(
                    layout, junction.main.tags, sections, retire_ground=True
                ):
                    yield repair
                    break
    for run in sorted(
        (run for run in runs if not run.elevated_sections or run.intervening_ground),
        key=lambda run: (not run.shared, _terminal_priority(run, source)),
    ):
        for layout, sections in _terminal_layouts(
            run.deck,
            run.width,
            run.seat,
            run.approach,
            pavement,
            refine_farthest=not run.shared,
        ):
            ((_, contact),) = layout.deck_joins
            if _pavement_reaches_deck(layout.axes[0], run.deck, contact, visible):
                break
            if run.intervening_ground:
                sections = (*sections, *run.intervening_ground)
                layout = replace(
                    layout,
                    cuts=layout.footprint,
                    ground_sources=frozenset(way for way, _, _ in sections),
                )
            if repair := fit(
                layout,
                run.tags,
                (*sections, *run.replaced_deck_sections),
                retire_ground=bool(run.intervening_ground),
            ):
                yield repair
                break
