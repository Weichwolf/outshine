"""Fit observed motorway forks against assembled pavement."""

from dataclasses import replace
from itertools import chain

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
    mapped_road_forks,
    road_fork_exits,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS, carriageway_width
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    indexed_surface_elevations,
)

from .road_connection_repairs import fit_road_connection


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
            arms.append((axis, exit.course.sections[-1][2].length - port))
        else:
            arms.append((exit.axis, 0.0))
    if swap:
        exits = exits[::-1]
        arms.reverse()
    main, branch = exits
    (main_axis, main_cut), (branch_axis, branch_cut) = arms
    inlet = fork.inlet.axis
    lead = substring(inlet, station, inlet.length)
    spine = shapely.LineString(
        [*lead.coords, *fork.stem.axis.coords[1:], *main_axis.coords[1:]]
    )
    feeders = [RoadFeeder(branch_axis.reverse(), branch_cut, deck=branch.deck)]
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
                (exit.course.sections[-1][0] for exit in exits if exit.deck is None),
                (extra.course.sections[0][0] for extra in inlets),
            )
        )
        layout = replace(layout, ground_sources=sources)
    return layout, exits


def _replaced_sections(fork, seats, layout, inlets):
    limits = (
        shapely.Point(layout.axes[0].coords[-1]),
        shapely.Point(layout.axes[1].coords[0]),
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
        for swap in (False, True):
            layout, seats = _fork_layout(fork, width, ports, exits, inlets, swap=swap)
            if layout is not None:
                yield layout, seats


def road_fork_repairs(source, world, radius):
    unfitted = {
        cap.source_id
        for cap in getattr(world, "unfitted_routes", ())
        if cap.material in CARRIAGEWAY_MATERIALS
    }
    graph = getattr(source, "transport_graph", None)
    if not unfitted or graph is None or not hasattr(source, "road_terrain"):
        return
    claimed = {
        (way, layer)
        for repair in world.architecture.road_forks
        for way, layer, _ in repair.connection.replaced_source_sections
    }
    extent = shapely.box(-radius, -radius, radius, radius)
    forks = tuple(
        fork
        for fork in mapped_road_forks(graph, source.metric, extent)
        if any(
            way in unfitted and (way, layer) not in claimed
            for way, layer, _ in fork.stem.sections
        )
    )
    if not forks:
        return
    pavement = Mesh(*world.ground_pavement("road"))
    if not len(pavement.triangles):
        return
    ways = {
        id(axis): tags["id"]
        for name, axis, tags in chain(source.features, source.viaduct_context)
        if name == "transportation" and "id" in tags
    }
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    elevation = indexed_surface_elevations((pavement.vertices, pavement.triangles))
    occupied = shapely.union_all(world.architecture.building_footprints)
    for fork in forks:
        tags = dict(fork.tags)
        width = carriageway_width(tags)
        if width is None:
            continue
        exits = road_fork_exits(
            fork, graph, source.metric, world.architecture.viaducts, ways, width
        )
        if not exits:
            continue
        incoming = road_fork_inlets(graph, fork, exits, source.metric)
        variants = (incoming, ()) if incoming else ((),)
        for inlets in variants:
            for layout, seats in _layouts(
                fork, inlets, exits, pavement, width, GRADE_LIMITS[tags["class"]]
            ):
                if not extent.covers(layout.footprint):
                    continue
                repair = fit_road_connection(
                    source, world, layout, tags, ground, pavement, elevation, occupied
                )
                if repair is not None:
                    sections = _replaced_sections(fork, seats, layout, inlets)
                    yield replace(
                        repair,
                        connection=replace(
                            repair.connection, replaced_source_sections=sections
                        ),
                    )
                    break
