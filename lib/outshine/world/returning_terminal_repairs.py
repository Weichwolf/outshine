"""Fit a returning motorway terminal as two surfaces with a shared seam."""

from dataclasses import dataclass, replace
from functools import cached_property
from itertools import islice
from time import monotonic

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.road_bridge_networks import RoadBridgeNetwork
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_deck_connection import (
    RoadSpanLayout,
    _span_axis,
    _span_deck_seat,
    ground_port_combinations,
    ground_port_stations,
    road_tie_edge,
)
from outshine.architecture.transport.road_terminals import mapped_road_terminals
from outshine.architecture.transport.stacked_road_profiles import RoadOpening
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
    SLAB_DEPTH,
)
from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import CARRIAGEWAY_MATERIALS, route_area

from .returning_road_repairs import FORK_SEARCH_TIME_S, _connections, _fit_group
from .road_connection_repairs import RoadConnectionRepair
from .road_terminal_repairs import _owned_ground
from .terminal_crossing_supports import fit_terminal_under_revised_supports

SEAM_TRIALS = 3
GROUND_PORT_TRIALS = 6


@dataclass(frozen=True)
class ReturningTerminalRepair:
    spans: tuple[RoadConnectionRepair, ...]
    supports: dict[int, RoadBridgeNetwork]

    def revise_connection(self, connection):
        if (
            self.supports
            and (road := self.supports.get(id(connection.road))) is not None
        ):
            return replace(connection, road=road)
        return connection

    @cached_property
    def ground_cuts(self):
        return shapely.union_all(
            [
                span.cuts
                for span in self.spans
                if span.connection.road.ground_replacements
            ]
        )

    def revise_repairs(self, repairs):
        return tuple(self._revise_repair(item) for item in repairs)

    def _revise_repair(self, item):
        connection = self.revise_connection(item.connection)
        if not self.ground_cuts.intersects(connection.road.footprint):
            return (
                replace(item, connection=connection)
                if connection is not item.connection
                else item
            )
        floors = []
        for name, floor, domain, clearance in item.floors:
            if name in CARRIAGEWAY_MATERIALS:
                domain = domain.difference(self.ground_cuts)
            if domain.area > CONTACT_TOLERANCE_M**2:
                floors.append((name, floor, domain, clearance))
        return replace(
            item,
            connection=connection,
            cuts=item.cuts.union(self.ground_cuts),
            floors=tuple(floors),
        )


def _elevated_sections(run, axis):
    reach = axis.buffer(CONTACT_TOLERANCE_M, cap_style="flat")
    return tuple(
        (way, layer, part)
        for way, layer, section in run.elevated_sections
        for part in shapely.get_parts(section.intersection(reach))
        if part.geom_type == "LineString" and part.length > CONTACT_TOLERANCE_M
    )


def _seats(run):
    axis, width = run.seat, run.width
    lengths = np.linalg.norm(np.diff(np.asarray(axis.coords), axis=0), axis=1)
    midpoints = np.cumsum(lengths) - lengths / 2
    stop = axis.project(run.return_crossing) - width
    for station in midpoints[(midpoints > width) & (midpoints < stop)][:SEAM_TRIALS]:
        tail = substring(axis, station, axis.length)
        seat = _span_deck_seat(tail, route_area(tail, width), run.deck, -1, width)
        if seat is None:
            continue
        course, area, deck_join = seat
        if not _span_axis(course) or area.geom_type != "Polygon" or not area.is_valid:
            continue
        sections = _elevated_sections(run, course)
        if not sections:
            continue
        extension = substring(axis, 0, station)
        seam = road_tie_edge(tail.reverse(), width)
        layout = RoadSpanLayout(
            (course,), area, (), (deck_join,), shapely.Polygon(), span_seams=(seam,)
        )
        yield extension, layout, sections


def _layouts(run, pavement, extent):
    approach = run.approach.road
    base, width = approach.axis.reverse(), run.width
    if shapely.Point(base.coords[-1]).distance(shapely.Point(run.seat.coords[0])) > (
        CONTACT_TOLERANCE_M
    ):
        return
    ports = ground_port_stations(base, width, pavement, approach.grade)
    seats = tuple(_seats(run))
    combinations = ground_port_combinations(
        (seats, ports[:GROUND_PORT_TRIALS]), SEAM_TRIALS * GROUND_PORT_TRIALS
    )
    for (extension, high, high_sections), port in combinations:
        lead = substring(base, port, base.length)
        ground_sections = _owned_ground(run.approach, lead)
        if not ground_sections:
            continue
        axis = shapely.LineString([*lead.coords, *extension.coords[1:]])
        if not _span_axis(axis):
            continue
        low = RoadSpanLayout(
            (axis,),
            route_area(axis, width),
            (road_tie_edge(axis.reverse(), width),),
            (),
            route_area(lead, 2 * width),
            frozenset(way for way, _, _ in ground_sections),
            high.span_seams,
        )
        elevated = _elevated_sections(run, extension)
        if not elevated or not all(
            extent.covers(item.footprint) for item in (low, high)
        ):
            continue
        overlap = polygonal_area(low.footprint.intersection(high.footprint))
        openings = ()
        if overlap.area > CONTACT_TOLERANCE_M * width:
            openings = (
                RoadOpening(1, 0, overlap, DEFAULT_ROAD_CLEARANCE_M + SLAB_DEPTH),
            )
        yield (
            (low, high),
            openings,
            (
                (*ground_sections, *elevated),
                high_sections,
            ),
        )


def returning_terminal_repairs(source, scene, radius):
    graph = getattr(source, "road_bridge_graph", None)
    if graph is None or not hasattr(source, "road_terrain"):
        return
    if not scene.architecture.viaducts:
        return
    extent = shapely.box(-radius, -radius, radius, radius)
    runs = iter(
        mapped_road_terminals(
            source, scene.architecture.viaducts, extent, returning_only=True
        )
    )
    pavement = Mesh(*scene.ground_pavement("road"))
    if not len(pavement.triangles):
        return
    occupied = shapely.union_all(scene.architecture.building_footprints)
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    revisable = {
        id(item.connection.road)
        for item in (
            *scene.architecture.road_forks,
            *scene.architecture.road_terminal_connections,
        )
    }
    deadline = monotonic() + FORK_SEARCH_TIME_S
    for run in runs:
        if monotonic() >= deadline:
            return
        layers = 0, run.tags["layer"]
        styles = run.tags | {"layer": layers[0]}, run.tags
        for layouts, openings, claims in islice(_layouts(run, pavement, extent), 6):
            if monotonic() >= deadline:
                return
            solution = _fit_group(
                source,
                scene,
                layouts,
                styles,
                ground,
                pavement,
                occupied,
                openings,
                None,
                deadline,
            )
            supports = {}
            if solution is None:
                alternative = fit_terminal_under_revised_supports(
                    source,
                    scene,
                    layouts,
                    styles,
                    ground,
                    pavement,
                    occupied,
                    openings,
                    deadline,
                    revisable,
                )
                if alternative is None:
                    continue
                solution, supports = alternative
            prepared, fitted, cuts = solution
            repairs = _connections(
                scene, fitted, cuts, prepared, openings, layouts, claims, layers
            )
            if repairs is not None:
                yield ReturningTerminalRepair(repairs, supports)
