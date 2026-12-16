"""Plan and mount coupled road forks where a returning exit crosses the inlet."""

from dataclasses import dataclass, replace
from itertools import chain, islice
from time import monotonic

import shapely

from outshine.architecture.transport.deck_clearance import SLAB_DEPTH
from outshine.architecture.transport.returning_road_forks import (
    course_sections,
    returning_fork_layouts,
    returning_road_fork,
)
from outshine.architecture.transport.road_benches import RetainedRoadBench
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_deck_connection import (
    ground_port_stations,
    prepare_road_span,
)
from outshine.architecture.transport.road_forks import (
    RoadFork,
    RoadForkExit,
    mapped_road_forks,
    road_fork_exits,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS, carriageway_width
from outshine.architecture.transport.road_profile_contacts import road_span_joins
from outshine.architecture.transport.route_tiles import geography
from outshine.architecture.transport.stacked_road_profiles import (
    RoadOpening,
    crossing_area,
    fit_stacked_road_profiles,
)
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
    Viaduct,
    draw_viaduct,
    lift_road_viaduct,
)
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    GroundRouteReplacement,
    indexed_surface_elevations,
)

from .road_connection_repairs import (
    RoadConnectionRepair,
    _clearance_floors,
    _raised_clearance,
    _retained_floors,
    protected_road_cuts,
)
from .road_fork_repairs import _layouts, _replaced_sections

FORK_SEARCH_TIME_S = 24.0
GROUND_PORT_TRIALS = 4
LOWER_LAYOUT_TRIALS = 2


@dataclass(frozen=True, slots=True)
class CoupledRoadRepair:
    spans: tuple[RoadConnectionRepair, ...]
    lifted: Viaduct | None

    def replace_decks(self, decks):
        if self.lifted is None:
            return decks
        key = self.lifted.outline_id, self.lifted.outline_layer
        return tuple(
            replace(deck, deck_grade=self.lifted.deck_grade)
            if (deck.outline_id, deck.outline_layer) == key
            else deck
            for deck in decks
        )


def retained_lower_road_benches(world, spans):
    benches = world.architecture.road_benches
    if not benches:
        return ()
    pavement = shapely.union_all(
        [area for span in spans for name, _, area, _ in span.floors if name == "road"]
    )
    return tuple(
        RetainedRoadBench(bench, overlap)
        for bench in benches
        if (overlap := polygonal_area(bench.footprint.intersection(pavement))).area
        > CONTACT_TOLERANCE_M**2
    )


@dataclass(frozen=True, slots=True)
class _Fork:
    observed: RoadFork
    exits: tuple[RoadForkExit, RoadForkExit]
    width: float
    tags: dict

    @property
    def layer(self):
        return self.tags["layer"]

    @property
    def grade(self):
        return GRADE_LIMITS[self.tags["class"]]


def _candidate_forks(source, world, graph, extent):
    unfitted = {
        cap.source_id
        for cap in world.unfitted_routes
        if cap.material in CARRIAGEWAY_MATERIALS
    }
    claimed = {
        way
        for repair in world.architecture.road_forks
        for way, _, _ in repair.connection.replaced_source_sections
    }
    if not unfitted:
        return
    ways = {
        id(axis): tags["id"]
        for name, axis, tags in chain(source.features, source.viaduct_context)
        if name == "transportation" and "id" in tags
    }
    for fork in mapped_road_forks(graph, source.metric, extent):
        keys = {
            way for course in (fork.stem, *fork.exits) for way, _, _ in course.sections
        }
        tags = dict(fork.tags)
        width = carriageway_width(tags)
        if (
            not keys & unfitted
            or keys & claimed
            or width is None
            or tags.get("layer") is None
        ):
            continue
        exits = road_fork_exits(
            fork, graph, source.metric, world.architecture.viaducts, ways, width
        )
        if exits:
            yield _Fork(fork, exits, width, tags)


def _deck_lifts(world, layout, layer, source, graph):
    for surface in world.viaduct_surfaces:
        deck = surface.deck
        if deck.outline_layer <= layer or not deck.footprint.intersects(
            layout.footprint
        ):
            continue
        owned = [
            (axis, tags)
            for name, axis, tags in chain(source.features, source.viaduct_context)
            if name == "transportation" and id(axis) in deck.carriageways
        ]
        sources = {tags.get("id") for _, tags in owned}
        nodes = {
            node
            for path in graph.bridge_road_paths
            if path.source[1] in sources
            for node in path.nodes
        }
        fixed = [
            shapely.Point(source.metric(*geography(node.point))[0])
            for first, last in graph.connections("motor")
            for node, other in ((first, last), (last, first))
            if node in nodes and other not in nodes
        ]
        fixed.extend(
            shapely.Point(point)
            for axis, _ in owned
            for point in (axis.coords[0], axis.coords[-1])
        )
        lifted = lift_road_viaduct(
            deck,
            layout.footprint,
            SLAB_DEPTH,
            GRADE_LIMITS["motorway"],
            fixed_contacts=fixed,
        )
        if lifted is not None:
            yield lifted


def _openings(layouts):
    result = []
    for a, b in ((0, 1), (0, 2), (1, 2)):
        seam = shapely.union_all(layouts[a].span_seams) if (a, b) == (0, 1) else None
        overlap = crossing_area(layouts[a].footprint, layouts[b].footprint, seam=seam)
        if overlap.area > CONTACT_TOLERANCE_M**2:
            result.append(
                RoadOpening(a, b, overlap, DEFAULT_ROAD_CLEARANCE_M + SLAB_DEPTH)
            )
    if {item.lower for item in result} == {1, 2}:
        return tuple(result)
    return ()


def _fit_group(
    source,
    world,
    layouts,
    styles,
    ground,
    pavement,
    occupied,
    openings,
    lift,
    deadline,
    *,
    road_supports=None,
    retained_grading=(),
):
    individual = tuple(protected_road_cuts(source, layout) for layout in layouts)
    cuts = shapely.union_all(individual)
    revised = {}
    if lift is not None:
        buffers = MeshBuffers()
        draw_viaduct(buffers, lift, source.height)
        revised[lift.outline_id, lift.outline_layer] = buffers["bridge deck"]
    pavement_height = indexed_surface_elevations(
        (pavement.vertices, pavement.triangles)
    )
    prepared = []
    for layout, tags, cut in zip(layouts, styles, individual, strict=True):
        floors = tuple(
            _retained_floors(world, layout.footprint, cuts, fitted_only=False)
        )
        raised = _raised_clearance(
            world,
            layout,
            tags["layer"],
            revised_soffits=revised,
            road_supports=road_supports,
        )
        grading = tuple(
            (bench.mesh, domain, CONTACT_TOLERANCE_M)
            for bench in retained_grading
            if bench.footprint.intersects(layout.footprint)
            and (
                domain := polygonal_area(
                    bench.footprint.intersection(layout.footprint).difference(cuts)
                )
            ).area
            > CONTACT_TOLERANCE_M**2
        )
        span = prepare_road_span(
            replace(layout, cuts=cut),
            tags,
            ground,
            pavement_height,
            cut_depth_m=SLAB_DEPTH,
            occupied=occupied.union(raised.columns),
            ground_pavement=pavement,
            lower=(
                *_clearance_floors(source, floors, layout.footprint),
                *raised.floors,
                *grading,
            ),
            upper=raised.ceilings,
        )
        if span is None:
            return None
        prepared.append(span)
    fitted = fit_stacked_road_profiles(
        tuple(span.profile for span in prepared),
        openings,
        ground,
        source,
        joins=road_span_joins(layout.span_seams for layout in layouts),
        deadline=deadline,
    )
    if fitted is not None:
        return prepared, fitted, cuts
    return None


def _road_ownership(plan, upper_ground, lower, seats, layouts):
    head, tail, base = layouts
    direct = plan.direct.course
    returning = plan.returning.course
    seats_end = tuple(
        course.axis.project(shapely.Point(layout.axes[0].coords[-1]))
        for course, layout in ((direct, head), (returning, tail))
    )
    inlet = lower.observed.inlet
    low_start = inlet.axis.project(shapely.Point(base.axes[0].coords[0]))
    return (
        (
            *upper_ground,
            *plan.fork.stem.sections,
            *course_sections(direct, 0, seats_end[0]),
        ),
        course_sections(returning, 0, seats_end[1]),
        (
            *course_sections(inlet, low_start, inlet.axis.length),
            *_replaced_sections(lower.observed, seats, base, ()),
        ),
    )


def _connections(world, fitted, cuts, prepared, openings, layouts, claims, layers):
    repairs = []
    for index, (span, top, sections, layer) in enumerate(
        zip(prepared, fitted, claims, layers, strict=True)
    ):
        connection = span.connection(top, layer)
        if connection is None:
            return None
        keep_clear = shapely.union_all(
            [layouts[item.lower].footprint for item in openings if item.upper == index]
        )
        road = replace(
            connection.road,
            pier_exclusions=connection.road.pier_exclusions.union(keep_clear),
            ground_replacements=tuple(
                GroundRouteReplacement(way, line)
                for way, level, line in sections
                if level == 0
            ),
        )
        repairs.append(
            RoadConnectionRepair(
                replace(connection, road=road, replaced_source_sections=sections),
                cuts,
                tuple(_retained_floors(world, road.footprint, cuts)),
            )
        )
    return tuple(repairs)


def _crossing_fork_groups(candidates):
    for upper in candidates:
        plan = returning_road_fork(upper.observed, upper.exits)
        if plan is None:
            continue
        entry = plan.fork.inlet.axis
        lower_forks = [
            lower
            for lower in candidates
            if lower.layer < upper.layer
            and any(
                entry.intersects(course.axis)
                for course in (lower.observed.stem, *lower.observed.exits)
            )
        ]
        if lower_forks:
            yield upper, plan, lower_forks


def coupled_road_fork_repairs(source, world, radius):
    graph = getattr(source, "transport_graph", None)
    if graph is None or not hasattr(source, "road_terrain"):
        return
    extent = shapely.box(-radius, -radius, radius, radius)
    groups = tuple(
        _crossing_fork_groups(tuple(_candidate_forks(source, world, graph, extent)))
    )
    if not groups:
        return
    pavement = Mesh(*world.ground_pavement("road"))
    if not len(pavement.triangles):
        return
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    occupied = shapely.union_all(world.architecture.building_footprints)
    deadline = monotonic() + FORK_SEARCH_TIME_S
    for upper, plan, lower_forks in groups:
        entry = plan.fork.inlet.axis
        ports = sorted(ground_port_stations(entry, upper.width, pavement, upper.grade))[
            :GROUND_PORT_TRIALS
        ]
        for lower in lower_forks:
            styles = upper.tags, upper.tags, lower.tags
            bases = tuple(
                islice(
                    _layouts(
                        lower.observed,
                        (),
                        lower.exits,
                        pavement,
                        lower.width,
                        lower.grade,
                    ),
                    LOWER_LAYOUT_TRIALS,
                )
            )
            for port in ports:
                for head, tail, upstream in returning_fork_layouts(
                    plan, port, upper.width
                ):
                    if monotonic() >= deadline:
                        return
                    if not all(
                        extent.covers(layout.footprint)
                        and layout.footprint.intersection(occupied).area <= 1e-6
                        for layout in (head, tail)
                    ):
                        continue
                    lifts = tuple(_deck_lifts(world, head, upper.layer, source, graph))
                    for base, seats in bases:
                        layouts = head, tail, base
                        openings = _openings(layouts)
                        if not openings or not extent.covers(base.footprint):
                            continue
                        for lift in (None, *lifts):
                            if monotonic() >= deadline:
                                return
                            solution = _fit_group(
                                source,
                                world,
                                layouts,
                                styles,
                                ground,
                                pavement,
                                occupied,
                                openings,
                                lift,
                                deadline,
                                retained_grading=world.architecture.road_benches,
                            )
                            if solution is None:
                                continue
                            prepared, fitted, cuts = solution
                            claims = _road_ownership(
                                plan, upstream, lower, seats, layouts
                            )
                            spans = _connections(
                                world,
                                fitted,
                                cuts,
                                prepared,
                                openings,
                                layouts,
                                claims,
                                (upper.layer, upper.layer, lower.layer),
                            )
                            if spans is not None:
                                yield CoupledRoadRepair(spans, lift)
