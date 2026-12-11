"""Fit observed motorway forks against assembled pavement."""

from collections import defaultdict
from dataclasses import replace
from itertools import chain, islice
from time import monotonic

import shapely
from shapely.ops import substring

from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_deck_connection import (
    RoadFeeder,
    ground_port_combinations,
    ground_port_stations,
    plan_road_span,
)
from outshine.architecture.transport.road_fork_inlets import road_fork_inlets
from outshine.architecture.transport.road_forks import (
    ground_exit_continuations,
    mapped_linked_road_forks,
    mapped_road_forks,
    road_course_exits,
    road_fork_exits,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS, carriageway_width
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    indexed_surface_elevations,
)

from .coupled_forks import fit_coupled_fork
from .road_connection_repairs import fit_road_connection
from .road_fork_departures import fit_fork_departure
from .road_fork_pavement import covers_departure_gap, unbuilt_departure_sections
from .road_merge_approaches import separated_merge_exits

COUPLED_FORK_SEARCH_S = 18.0


def _inlet_sources(sections, reach):
    for way, _, axis in reversed(sections):
        if reach <= CONTACT_TOLERANCE_M:
            break
        yield way
        reach -= axis.length


def _fork_layout(fork, width, stations, exits, inlets, *, swap=False):
    ports = iter(stations)
    station = next(ports)
    arms = []
    for exit in exits:
        if exit.deck is None:
            port = next(ports)
            axis = substring(exit.axis, 0, exit.axis.length - port)
            ground_length = sum(
                line.length
                for _, _, line in exit.course.sections[-exit.ground_section_count :]
            )
            arms.append((axis, ground_length - port))
        else:
            arms.append((exit.axis, 0.0))
    if swap:
        exits = exits[::-1]
        arms.reverse()
    main = exits[0]
    main_axis, main_cut = arms[0]
    inlet = fork.inlet.axis
    lead = substring(inlet, station, inlet.length)
    spine = shapely.LineString(
        [*lead.coords, *fork.stem.axis.coords[1:], *main_axis.coords[1:]]
    )
    feeders = [
        RoadFeeder(axis.reverse(), cut, deck=exit.deck, receiving_axis=index)
        for index, (exit, (axis, cut)) in enumerate(
            zip(exits[1:], arms[1:], strict=True)
        )
    ]
    for extra, port in zip(inlets, ports, strict=True):
        axis = extra.course.axis
        ground = extra.course.sections[0][2]
        receiver = 1 - extra.receiver if swap and extra.receiver < 2 else extra.receiver
        feeders.append(
            RoadFeeder(
                substring(axis, port, axis.length),
                ground.length - port,
                receiving_axis=receiver,
            )
        )
    layout = plan_road_span(
        spine,
        width,
        (lead.length, main_cut),
        deck_ends=(None, main.deck),
        feeders=feeders,
    )
    if layout is not None:
        sources = frozenset(
            chain(
                _inlet_sources(fork.inlet.sections, lead.length),
                (
                    way
                    for exit in exits
                    if exit.deck is None
                    for way, _, _ in exit.course.sections[-exit.ground_section_count :]
                ),
                (extra.course.sections[0][0] for extra in inlets),
            )
        )
        layout = replace(layout, ground_sources=sources)
    return layout, exits


def _replaced_sections(fork, seats, layout, inlets):
    limits = (
        shapely.Point(layout.axes[0].coords[-1]),
        *(shapely.Point(axis.coords[0]) for axis in layout.axes[1 : len(seats)]),
    )
    within = []
    for seat, endpoint in zip(seats, limits, strict=True):
        course = seat.course
        approach = substring(course.axis, 0, course.axis.project(endpoint))
        area = approach.buffer(CONTACT_TOLERANCE_M)
        for way, layer, line in course.sections:
            within.extend(
                (way, layer, part)
                for part in shapely.get_parts(line.intersection(area))
                if part.geom_type == "LineString" and part.length > CONTACT_TOLERANCE_M
            )
    return (
        *fork.stem.sections,
        *within,
        *(part for extra in inlets for part in extra.course.sections[1:]),
    )


def _layouts(fork, inlets, exits, pavement, width, grade):
    ground_runs = (
        fork.inlet.axis,
        *(exit.course.sections[-1][2].reverse() for exit in exits if exit.deck is None),
        *(extra.course.sections[0][2] for extra in inlets),
    )
    stations = tuple(
        ground_port_stations(axis, width, pavement, grade) for axis in ground_runs
    )
    for ports in ground_port_combinations(stations, 6):
        for swap in (False, True) if len(exits) == 2 else (False,):
            layout, seats = _fork_layout(fork, width, ports, exits, inlets, swap=swap)
            if layout is not None:
                yield layout, seats


def _linked_exits(fork, exits):
    direct, *branches = exits
    connector = fork.connector
    for first, second in (branches, branches[::-1]):
        course = first.course
        via = replace(
            course,
            axis=shapely.LineString([*connector.axis.coords, *course.axis.coords[1:]]),
            sections=(*connector.sections, *course.sections),
            nodes=(*connector.nodes, *course.nodes[1:]),
        )
        axis = shapely.LineString([*connector.axis.coords, *first.axis.coords[1:]])
        yield direct, replace(first, course=via, axis=axis), second


def _fork_candidates(forks, graph, project, decks, ways):
    unresolved = []
    for fork in forks:
        width = carriageway_width(dict(fork.tags))
        if width is None:
            continue
        exits = road_fork_exits(fork, graph, project, decks, ways, width)
        if exits:
            incoming = road_fork_inlets(graph, fork, exits, project)
            yield fork, width, exits, incoming
        else:
            unresolved.append(fork)
    for linked in mapped_linked_road_forks(graph, project, unresolved):
        fork = linked.upstream
        courses = (linked.direct, linked.connector, *linked.branches, fork.stem)
        if (
            linked.inlets
            or len({layer for course in courses for _, layer, _ in course.sections})
            != 1
        ):
            continue
        width = carriageway_width(dict(fork.tags))
        exits = road_course_exits(
            (linked.direct, *linked.branches), graph, project, decks, ways, width
        )
        if exits:
            for configuration in _linked_exits(linked, exits):
                yield fork, width, configuration, ()


def _covers_unfitted_road(sections, unfitted, claimed):
    return any(
        (way, layer) not in claimed
        and any(
            axis.intersection(cap).length > CONTACT_TOLERANCE_M
            for cap in unfitted.get(way, ())
        )
        for way, layer, axis in sections
    )


def road_fork_repairs(
    source, world, radius, *, retained=(), allow_coupled=True, planning_decks=None
):
    unfitted = defaultdict(list)
    for cap in getattr(world, "unfitted_routes", ()):
        if cap.material in CARRIAGEWAY_MATERIALS:
            unfitted[cap.source_id].append(cap.footprint)
    if not hasattr(source, "road_terrain") or not (unfitted or world.viaduct_surfaces):
        return
    graph = getattr(source, "road_bridge_graph", None)
    if graph is None:
        graph = getattr(source, "transport_graph", None)
    if graph is None:
        return
    claimed = {
        (way, layer)
        for repair in world.architecture.road_forks
        for way, layer, _ in repair.connection.replaced_source_sections
    }
    extent = shapely.box(-radius, -radius, radius, radius)
    forks = tuple(mapped_road_forks(graph, source.metric, extent))
    if not forks:
        return
    ways = {
        id(axis): tags["id"]
        for name, axis, tags in chain(source.features, source.viaduct_context)
        if name == "transportation" and "id" in tags
    }
    candidates = []
    for fork, width, exits, incoming in _fork_candidates(
        forks, graph, source.metric, world.architecture.viaducts, ways
    ):
        caps = _covers_unfitted_road(
            chain(fork.stem.sections, *(exit.course.sections for exit in exits)),
            unfitted,
            claimed,
        )
        gaps = unbuilt_departure_sections(
            world, fork.stem.axis.coords[-1], exits, width, extent, claimed
        )
        if caps or gaps:
            candidates.append((fork, width, exits, incoming, gaps))
    if not candidates:
        return
    pavement = Mesh(*world.ground_pavement("road"))
    if not len(pavement.triangles):
        return
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    elevation = indexed_surface_elevations((pavement.vertices, pavement.triangles))
    occupied = shapely.union_all(world.architecture.building_footprints)
    mounted = tuple(repair.connection for repair in world.architecture.road_forks)
    coupled_deadline = None
    for fork, width, exits, incoming, gaps in candidates:
        tags = dict(fork.tags)
        approaches = separated_merge_exits(exits, width, mounted, graph, source.metric)
        continuations = ground_exit_continuations(exits, graph, source.metric)
        alternatives = chain(
            ((outlets, True) for outlets in approaches),
            ((exits, False),),
            ((outlets, False) for outlets in continuations),
        )
        for outlets, separated_merge in alternatives:
            for inlets in (incoming, ()) if incoming else ((),):
                layouts = _layouts(
                    fork, inlets, outlets, pavement, width, GRADE_LIMITS[tags["class"]]
                )
                if separated_merge:
                    layouts = islice(layouts, len(outlets))
                for layout, seats in layouts:
                    if not extent.covers(layout.footprint):
                        continue
                    sections = _replaced_sections(fork, seats, layout, inlets)
                    if not (
                        _covers_unfitted_road(sections, unfitted, claimed)
                        or covers_departure_gap(sections, gaps)
                    ):
                        continue
                    repair = fit_road_connection(
                        source,
                        world,
                        layout,
                        tags,
                        ground,
                        pavement,
                        elevation,
                        occupied,
                        observed_sections=sections,
                    )
                    if repair is not None:
                        yield replace(
                            repair,
                            connection=replace(
                                repair.connection, replaced_source_sections=sections
                            ),
                        )
                        break
                    if retained and separated_merge and allow_coupled:
                        if coupled_deadline is None:
                            coupled_deadline = monotonic() + COUPLED_FORK_SEARCH_S
                        if monotonic() >= coupled_deadline:
                            continue
                        try:
                            coupled = fit_coupled_fork(
                                source,
                                world,
                                layout,
                                tags,
                                ground,
                                pavement,
                                elevation,
                                occupied,
                                retained=retained,
                                sections=sections,
                                deadline=coupled_deadline,
                            )
                        except (ValueError, shapely.GEOSException):
                            continue
                        if coupled is not None:
                            yield coupled
                            break
        if gaps and allow_coupled:
            if coupled_deadline is None:
                coupled_deadline = monotonic() + COUPLED_FORK_SEARCH_S
            for outlets in chain(
                (exits,), ground_exit_continuations(exits, graph, source.metric)
            ):
                departure = fit_fork_departure(
                    source,
                    world,
                    fork,
                    outlets,
                    width,
                    gaps,
                    ground,
                    pavement,
                    elevation,
                    occupied,
                    retained=retained,
                    extent=extent,
                    deadline=coupled_deadline,
                    planning_decks=planning_decks,
                    graph=graph,
                )
                if departure is not None:
                    yield departure
                    break
