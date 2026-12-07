"""Fit observed motorway forks against assembled pavement."""

from dataclasses import dataclass, replace
from itertools import chain

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.road_bridge_networks import ROAD_DECK_GUARD_WIDTH_M
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_deck_connection import (
    PAVEMENT_SEAM_M,
    FittedRoadConnection,
    RoadFeeder,
    fit_road_span,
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
from outshine.architecture.transport.surface import slab_for_rendering
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
    SLAB_DEPTH,
)
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    has_matching_surface,
)
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)

from .road_deck_repairs import _lower_surfaces, keeps_deck_headroom
from .road_overpass_replacements import _surface, rail_clearance_sweep


@dataclass(frozen=True, slots=True)
class RoadForkRepair:
    connection: FittedRoadConnection
    cuts: shapely.Geometry
    floors: tuple


def _retained_floors(world, area, cuts, *, fitted_only=True):
    for name, floor, domain, clearance in _lower_surfaces(
        world, area, fitted_only=fitted_only
    ):
        if name in CARRIAGEWAY_MATERIALS:
            domain = domain.difference(cuts)
        if domain.area > CONTACT_TOLERANCE_M**2:
            if fitted_only:
                used, indices = np.unique(floor.triangles, return_inverse=True)
                floor = Mesh(floor.vertices[used], indices.reshape(-1, 3))
            yield name, floor, domain, clearance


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
    inlet = fork.inlet.sections[-1][2]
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
    inlet = fork.inlet.sections[-1]
    start_sections = (inlet, *(extra.course.sections[0] for extra in inlets))
    outbound = tuple(exit.course.sections[-1] for exit in exits if exit.deck is None)
    sources = frozenset(way for way, _, _ in (*start_sections, *outbound))
    ground_runs = (
        inlet[2],
        *(axis.reverse() for _, _, axis in outbound),
        *(axis for _, _, axis in start_sections[1:]),
    )
    stations = tuple(
        ground_port_stations(axis, width, pavement, grade) for axis in ground_runs
    )
    for ports in ground_port_combinations(stations, 6):
        for swap in (False, True):
            layout, seats = _fork_layout(fork, width, ports, exits, inlets, swap=swap)
            if layout is not None:
                yield replace(layout, ground_sources=sources), seats


def protected_fork_cuts(source, layout):
    reach = layout.cuts.buffer(CONTACT_TOLERANCE_M, join_style="mitre")
    crossed = shapely.union_all(
        [
            route_area(axis, metres)
            for name, axis, row in source.features
            if name == "transportation"
            and row.get("id") not in layout.ground_sources
            and axis.intersects(reach)
            and (metres := at_grade_width(row)) is not None
        ]
    )
    return reach.difference(crossed)


def _clearance_floors(source, floors, footprint):
    for name, floor, domain, clearance in floors:
        if name == "rail ballast":
            axes = getattr(source, "surface_rail_lines", ())
            supported = [
                axis
                for axis in axes
                if axis.intersection(domain).length > CONTACT_TOLERANCE_M
            ]
            if supported:
                domain = domain.union(rail_clearance_sweep(supported, footprint))
        yield floor, domain, clearance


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
                cuts = protected_fork_cuts(source, layout)
                layout = replace(layout, cuts=cuts)
                floors = tuple(
                    _retained_floors(world, layout.footprint, cuts, fitted_only=False)
                )
                raised = []
                for buffer in (world["bridge deck"], *world.raised_pavement()):
                    surface, area = _surface({"deck": buffer}, "deck", layout.footprint)
                    if area.area > CONTACT_TOLERANCE_M**2:
                        raised.append((surface, area, DEFAULT_ROAD_CLEARANCE_M))
                connection = fit_road_span(
                    layout,
                    tags,
                    ground,
                    elevation,
                    cut_depth_m=SLAB_DEPTH,
                    occupied=occupied,
                    ground_pavement=pavement,
                    lower=(
                        *_clearance_floors(source, floors, layout.footprint),
                        *raised,
                    ),
                )
                if connection is not None:
                    sections = _replaced_sections(fork, seats, layout, inlets)
                    yield RoadForkRepair(
                        replace(connection, replaced_source_sections=sections),
                        cuts,
                        tuple(_retained_floors(world, layout.footprint, cuts)),
                    )
                    break


def _keeps_seams(world, connection):
    road = connection.road
    pavement = indexed_surface_elevations(world["road"])
    ground = indexed_surface_elevations(world.ground_pavement("road"))
    ground_count = len(road.anchors) - len(connection.contacts)
    seams = chain(
        ((edge, ground) for edge in road.anchors[:ground_count]),
        ((contact.edge, pavement) for contact in connection.contacts),
    )
    for shape, outside in seams:
        if not _keeps_contact(road, shape, outside):
            return False
    return True


def _keeps_contact(road, shape, outside):
    for edge in shapely.get_parts(shape):
        if edge.geom_type != "LineString" or edge.length <= CONTACT_TOLERANCE_M:
            return False
        ends = np.asarray(edge.coords)[[0, -1]]
        along = ends[1] - ends[0]
        step = 0.001 * along[::-1] * [-1, 1] / np.linalg.norm(along)
        points = shapely.get_coordinates(
            shapely.line_interpolate_point(
                edge, np.linspace(0.05, 0.95, 25), normalized=True
            )
        )
        if not shapely.contains_xy(road.footprint, *(points[len(points) // 2] + step)):
            step = -step
        expected = road.height(points + step)
        adjacent = outside(points - step, ceiling=expected + PAVEMENT_SEAM_M)
        if not np.isfinite(expected).all() or not np.allclose(
            adjacent, expected, rtol=0, atol=PAVEMENT_SEAM_M
        ):
            return False
    return True


def accepts_road_fork(world, repair):
    connection = repair.connection
    road = connection.road
    if not any(network is road for network in world.architecture.bridge_networks):
        return False
    footprint = road.footprint
    slab, count = slab_for_rendering(road.solid, len(road.top.triangles))
    surface, pavement_area = road.top, footprint
    if slab is not road.solid:
        surface = Mesh(slab.vertices, slab.triangles[:count])
        pavement_area = shapely.coverage_union_all(
            shapely.polygons(surface.vertices[surface.triangles, :2])
        )
    pavement, _ = _surface(world, "road", pavement_area)
    if (
        pavement is None
        or not has_matching_surface(pavement, surface, pavement_area, PAVEMENT_SEAM_M)
        or not _keeps_seams(world, connection)
        or not keeps_deck_headroom(
            world, road, footprint.buffer(-ROAD_DECK_GUARD_WIDTH_M)
        )
    ):
        return False
    retained = {
        name: (floor, area)
        for name, floor, area, _ in _retained_floors(world, footprint, repair.cuts)
    }
    return all(
        name in retained
        and has_matching_surface(retained[name][0], floor, domain, PAVEMENT_SEAM_M)
        for name, floor, domain, _ in repair.floors
    )
