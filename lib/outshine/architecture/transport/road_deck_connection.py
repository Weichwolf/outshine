"""Fit authored road connections with ground or bridge contacts."""

from dataclasses import dataclass, replace
from heapq import heappop, heappush
from itertools import product
from math import ceil
from time import monotonic

import numpy as np
import shapely
from shapely.affinity import affine_transform
from shapely.ops import split, substring

from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area, polygons
from outshine.geometry.route_sections import PROFILE_SPACING_M
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import indexed_surface_elevations, route_area

from .bridge_approaches import DESIGN_TIE_IN_M, extend_carriageway, road_tie_edge
from .bridge_junctions import patch_mesh
from .deck_clearance import SLAB_DEPTH
from .horizontal import plan_horizontal_axis
from .road_bridge_networks import (
    RoadBridgeNetwork,
    _solve_bridge_surface,
    _with_join_curvature,
    fit_bridge_surface,
)
from .road_bridge_terrain import BRIDGEHEAD_CROSSFALL
from .road_connection import MAXIMUM_SECTIONS
from .road_grade_contacts import (
    APPROACH_SLOPE_SAMPLE_M,
    TRACKS_PER_SIDE,
    fixed_join_curvature,
    pavement_edge_profile,
    surface_index,
)
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_class import route_directions
from .stacked_road_profiles import RoadSurface
from .surface import close_surface
from .viaducts import DEFAULT_ROAD_CLEARANCE_M, Viaduct, viaduct_columns
from .walk_network_profiles import fit_walk_network_opening

PAVEMENT_SEAM_M = 0.006


@dataclass(frozen=True, slots=True)
class RoadDeckContact:
    outline_id: int
    outline_layer: int
    pavement: shapely.Polygon
    edge: shapely.Geometry

    def matches_deck(self, deck):
        return (
            deck.outline_id == self.outline_id
            and deck.outline_layer == self.outline_layer
            and deck.footprint.buffer(CONTACT_TOLERANCE_M).covers(self.pavement)
        )


@dataclass(frozen=True, slots=True)
class FittedRoadConnection:
    road: RoadBridgeNetwork
    contacts: tuple[RoadDeckContact, ...]
    replaced_source_sections: tuple[tuple[int, int, shapely.LineString], ...] = ()
    span_seams: tuple[shapely.LineString, ...] = ()


def reframe_fitted_span(connection, source, target):
    """Project a fitted standalone span between nearby local metric frames."""
    road = connection.road
    if (
        road.outline is not None
        or any(
            (
                road.parking_cells,
                road.inferred_connections,
                road.aprons,
                road.ground_replacements,
                road.ground_seats,
                road.road_widths,
                road.ground_seams,
                road.tram_tracks,
                road.relocated_walks,
                road.lower_walk_network,
                road.stepped_walks,
                road.bents,
                road.through_trusses,
                road.relocated_piers,
            )
        )
        or road.piers is not None
        or road.retaining_edges is not None
    ):
        raise ValueError("Reprojection requires a standalone fitted span")
    if road.carriageways != frozenset(map(id, road.axes)):
        raise ValueError("The span owns references outside its fitted axes")

    sx, sy = np.asarray(target.metres) / np.asarray(source.metres)
    x, y = target.metric(source.lon, source.lat)[0]
    transform = (sx, 0, 0, sy, x, y)
    scale = np.array([sx, sy, 1])
    shift = np.array([x, y, source.datum - target.datum])

    def geometry(part):
        if part is None:
            return None
        return affine_transform(part, transform)

    def mesh(surface):
        return Mesh(surface.vertices * scale + shift, surface.triangles)

    axes = tuple(map(geometry, road.axes))
    return FittedRoadConnection(
        replace(
            road,
            footprint=geometry(road.footprint),
            lower_routes=geometry(road.lower_routes),
            pier_exclusions=geometry(road.pier_exclusions),
            carriageways=frozenset(map(id, axes)),
            top=mesh(road.top),
            solid=mesh(road.solid),
            ground_anchors=tuple(map(geometry, road.ground_anchors)),
            axes=axes,
            lane_dividers=geometry(road.lane_dividers),
            ground_paint=geometry(road.ground_paint),
            ground_pavement=geometry(road.ground_pavement),
            deck_seams=tuple(map(geometry, road.deck_seams)),
        ),
        tuple(
            replace(
                contact,
                pavement=geometry(contact.pavement),
                edge=geometry(contact.edge),
            )
            for contact in connection.contacts
        ),
        tuple(
            (way, layer, geometry(section))
            for way, layer, section in connection.replaced_source_sections
        ),
        tuple(map(geometry, connection.span_seams)),
    )


@dataclass(frozen=True, slots=True)
class RoadFeeder:
    axis: shapely.LineString
    cut_length_m: float = 0.0
    deck: Viaduct | None = None
    receiving_axis: int = 0
    width: float | None = None


@dataclass(frozen=True, slots=True)
class GroundJunctionArm:
    course: shapely.LineString
    width: float
    grade: float
    source: int
    tie_m: float


@dataclass(frozen=True, slots=True)
class RoadSpanLayout:
    axes: tuple[shapely.LineString, ...]
    footprint: shapely.Polygon
    ground_edges: tuple[shapely.LineString, ...]
    deck_joins: tuple[tuple[Viaduct, RoadDeckContact], ...]
    cuts: shapely.Geometry
    ground_sources: frozenset[int] = frozenset()
    span_seams: tuple[shapely.LineString, ...] = ()
    ground_arms: tuple[GroundJunctionArm, ...] = ()

    def clearance_layer(self, proposed_layer):
        return max(
            (proposed_layer, *(seat.outline_layer for _, seat in self.deck_joins))
        )


@dataclass(frozen=True, slots=True)
class RoadSpanSurface:
    layout: RoadSpanLayout
    profile: RoadSurface
    lower_area: shapely.Geometry
    pier_exclusions: shapely.Geometry
    grade_tracks: tuple = ()

    def with_join_curvature(self, problem):
        return (
            _with_join_curvature(problem, self.grade_tracks)[0]
            if self.grade_tracks
            else problem
        )

    def solve_with_fixed_grades(self, problem, deadline):
        return _solve_bridge_surface(
            self.with_join_curvature(problem), 0.0, time_limit_s=deadline - monotonic()
        )

    def connection(self, top, layer, *, replaces=None):
        try:
            slab = close_surface(top, SLAB_DEPTH)
        except (ValueError, shapely.GEOSException):
            return None
        layout = self.layout
        contacts = tuple(contact for _, contact in layout.deck_joins)
        road = RoadBridgeNetwork(
            layout.footprint,
            self.lower_area,
            self.pier_exclusions,
            layer,
            frozenset(map(id, layout.axes)),
            replaces,
            top,
            slab,
            layout.ground_edges,
            layout.axes,
            edge_markings=True,
            ground_pavement=polygonal_area(
                self.profile.terrain_relief_area.intersection(layout.footprint)
            ),
            road_widths=tuple(
                (axis, arm.width)
                for axis, arm in zip(layout.axes[1:], layout.ground_arms)
            ),
            deck_seams=(*(contact.edge for contact in contacts), *layout.span_seams),
        )
        return FittedRoadConnection(
            road,
            contacts,
            span_seams=layout.span_seams,
        )


@dataclass(frozen=True, slots=True)
class RoadDeckTerminal:
    deck: Viaduct
    edge: shapely.LineString
    retired: shapely.Polygon


def _retain_deck(deck, footprint):
    return replace(
        deck,
        footprint=footprint,
        pavement=polygonal_area(deck.pavement.intersection(footprint)),
        lane_space=polygonal_area(deck.lane_space.intersection(footprint)),
        road_paint=None
        if deck.road_paint is None
        else deck.road_paint.intersection(footprint),
        supports=tuple(
            item for item in viaduct_columns(deck) if footprint.covers(item[1])
        ),
    )


def cut_road_deck_terminal(deck, centre, direction, retiring, protected):
    if (
        deck.outline_id is None
        or deck.tracks
        or deck.walks
        or deck.stack_spacing is not None
        or deck.steel_truss
        or deck.stayed_spans
        or deck.shore_approaches
        or not deck.pavement.covers(shapely.Point(centre))
    ):
        return None
    tangent = np.asarray(direction, dtype=float)
    length = np.linalg.norm(tangent)
    if not np.isfinite(length) or length <= CONTACT_TOLERANCE_M:
        return None
    normal = tangent[::-1] * [-1, 1] / length
    lo, hi = np.asarray(deck.footprint.bounds).reshape(2, 2)
    reach = np.linalg.norm(hi - lo)
    crossing = shapely.LineString(centre + np.outer([-reach, reach], normal))
    pieces = [
        part
        for part in shapely.get_parts(deck.footprint.intersection(crossing))
        if part.geom_type == "LineString"
        and part.length > CONTACT_TOLERANCE_M
        and part.dwithin(shapely.Point(centre), CONTACT_TOLERANCE_M)
    ]
    if len(pieces) != 1:
        return None
    edge = pieces[0]
    ends = np.asarray(edge.coords)[[0, -1]]
    extend = (ends[1] - ends[0]) / edge.length * (4 * CONTACT_TOLERANCE_M)
    cutter = shapely.LineString(ends + [-extend, extend])
    parts = split(deck.footprint, cutter).geoms
    removed = [part for part in parts if part.contains(retiring)]
    if len(removed) != 1:
        return None
    retired = removed[0]
    if not retired.boundary.buffer(CONTACT_TOLERANCE_M).covers(edge):
        return None
    retained = polygonal_area(
        shapely.union_all([part for part in parts if part != retired])
    )
    if (
        retained.is_empty
        or not retained.boundary.buffer(CONTACT_TOLERANCE_M).covers(edge)
        or retired.buffer(-CONTACT_TOLERANCE_M).intersects(protected)
    ):
        return None
    return RoadDeckTerminal(_retain_deck(deck, retained), edge, retired)


def plan_deck_departure(deck, axis, width, land_length, reserved, *, arms=()):
    """Give a departure its own span while preserving every used part of the deck."""
    if (
        not _span_axis(axis)
        or width is None
        or not np.isfinite(width)
        or width <= 0
        or deck.outline_id is None
        or deck.tracks
        or deck.walks
        or deck.stack_spacing is not None
        or deck.steel_truss
        or deck.stayed_spans
        or deck.shore_approaches
        or not deck.pavement.covers(shapely.Point(axis.coords[0]))
    ):
        return None
    used = shapely.union_all(
        [
            deck.pavement,
            deck.lane_space,
            deck.road_paint,
            reserved,
            *deck.guard_contacts,
        ]
    ).intersection(deck.footprint)
    clearing = route_area(axis, 4 * width).difference(used.buffer(width / 4))
    pieces = tuple(
        part
        for part in polygons(deck.footprint.difference(clearing))
        if part.buffer(CONTACT_TOLERANCE_M).covers(used)
    )
    if len(pieces) != 1:
        return None
    (footprint,) = pieces
    parent = deck if footprint.equals(deck.footprint) else _retain_deck(deck, footprint)
    layout = (
        _plan_departure_junction(parent, axis, width, land_length, arms)
        if arms
        else plan_road_span(axis, width, (0, land_length), deck_ends=(parent, None))
    )
    if layout is None or layout.footprint.intersection(parent.footprint).area > (
        CONTACT_TOLERANCE_M**2
    ):
        return None
    return parent, layout


def _plan_departure_junction(parent, axis, width, land_length, arms):
    seat = _span_deck_seat(axis, route_area(axis, width), parent, 0, width)
    if seat is None or not 0 < land_length < axis.length:
        return None
    ramp, ribbon, join = seat
    point = shapely.Point(ramp.coords[-1])
    courses = tuple(substring(arm.course, 0, arm.tie_m) for arm in arms)
    if any(
        not _span_axis(course)
        or not point.dwithin(shapely.Point(course.coords[0]), CONTACT_TOLERANCE_M)
        for course in courses
    ):
        return None
    widths = tuple(arm.width for arm in arms)
    roads = tuple(zip(courses, widths, strict=True))
    footprint = shapely.union_all([ribbon, *(route_area(line, w) for line, w in roads)])
    edges = tuple(road_tie_edge(line, w) for line, w in roads)
    boundary = footprint.boundary.buffer(CONTACT_TOLERANCE_M)
    if footprint.geom_type != "Polygon" or not all(
        boundary.covers(edge) for edge in edges
    ):
        return None
    cuts = shapely.union_all(
        [
            route_area(
                substring(axis, axis.length - land_length, axis.length), 2 * width
            ),
            *(route_area(line, 2 * w) for line, w in roads),
        ]
    )
    return RoadSpanLayout(
        (ramp, *courses), footprint, edges, (join,), cuts, ground_arms=arms
    )


def _clearance_area(footprint, reservations):
    return polygonal_area(
        footprint.intersection(shapely.union_all([area for _, area, _ in reservations]))
    )


def fit_road_deck_connection(
    axis,
    tags,
    receiver,
    ground,
    road_height,
    *,
    cut_length_m,
    cut_depth_m,
    occupied,
    ground_pavement=None,
    lower=(),
    upper=(),
    direct_profile=False,
):
    width = carriageway_width(tags)
    if not (
        width is not None
        and axis.geom_type == "LineString"
        and not axis.is_empty
        and axis.is_simple
        and receiver.outline_id is not None
        and receiver.pavement.covers(shapely.Point(axis.coords[-1]))
        and 0 < cut_length_m < axis.length
        and axis.length / PROFILE_SPACING_M + len(axis.coords) <= MAXIMUM_SECTIONS
        and np.isfinite(cut_depth_m)
        and cut_depth_m >= 0
    ):
        return None
    ribbon = route_area(axis, width)
    overlap = polygonal_area(ribbon.intersection(receiver.footprint))
    end = shapely.Point(axis.coords[-1])
    seats = [
        part
        for part in polygons(overlap)
        if part.buffer(CONTACT_TOLERANCE_M).covers(end)
    ]
    if len(seats) != 1 or seats[0].intersects(shapely.Point(axis.coords[0])):
        return None
    fill = seats[0]
    footprint = ribbon.difference(fill)
    course = axis.difference(fill)
    toe = road_tie_edge(shapely.reverse(axis), width)
    outer_edge = ribbon.boundary.buffer(CONTACT_TOLERANCE_M)
    seam = shapely.union_all(
        [
            edge
            for edge in shapely.get_parts(
                footprint.boundary.intersection(fill.boundary)
            )
            if edge.geom_type == "LineString" and not outer_edge.covers(edge)
        ]
    )
    if (
        footprint.geom_type != "Polygon"
        or fill.geom_type != "Polygon"
        or course.geom_type != "LineString"
        or min(toe.length, seam.length) < width - CONTACT_TOLERANCE_M
        or footprint.intersection(occupied).area > 1e-6
    ):
        return None
    lower, upper = tuple(lower), tuple(upper)
    lower_area = _clearance_area(footprint, lower)

    cut = route_area(substring(axis, 0, cut_length_m), 2 * width).difference(lower_area)
    try:
        grade = GRADE_LIMITS[tags["class"]]
        breaks = (cut.boundary.intersection(footprint),)
        toe_height = road_height
        if ground_pavement is not None:
            profiles = _ground_profiles((toe,), ground_pavement, grade)
            if profiles is None:
                return None
            ((toe, distance, heights),) = profiles
            breaks += (toe,)

            def toe_height(xy):
                station = shapely.line_locate_point(toe, shapely.points(xy))
                return np.interp(station, distance, heights)

        def contact_height(xy):
            points = shapely.points(xy)
            on_ground, on_deck = (
                shapely.dwithin(points, edge, CONTACT_TOLERANCE_M)
                for edge in (toe, seam)
            )
            if direct_profile:
                t = shapely.line_locate_point(course, points, normalized=True)
                blend = t * t * (3 - 2 * t)
                seat = shapely.get_coordinates(seam.interpolate(0.5, normalized=True))
                z = toe_height(xy) * (1 - blend) + receiver.height(seat)[0] * blend
            else:
                z = ground.height(xy)
            z[on_ground] = toe_height(xy[on_ground])
            z[on_deck] = receiver.height(xy[on_deck])
            return z

        for crossing in polygons(polygonal_area(overlap.difference(fill))):
            ceiling = patch_mesh(
                crossing, receiver.soffit, np.asarray(axis.coords[0]), 2.0
            )
            upper += ((ceiling, crossing, DEFAULT_ROAD_CLEARANCE_M),)
        surface = patch_mesh(
            footprint,
            contact_height,
            np.asarray(axis.coords[0]),
            2.0,
            breaks=breaks,
        )
        if not np.isfinite(surface.vertices).all():
            return None
        top = fit_bridge_surface(
            surface,
            (course,),
            np.array([grade]),
            (toe, seam),
            (),
            (),
            ground,
            ground.source,
            clearance_floors=lower,
            clearance_ceilings=upper,
            terrain_relief_m=cut_depth_m,
            terrain_relief_area=cut,
            limit_grade_change=True,
            optimize=direct_profile,
        )
        if top is None:
            return None
        solid = close_surface(top, SLAB_DEPTH)
    except (ValueError, shapely.GEOSException):
        return None
    road = RoadBridgeNetwork(
        footprint,
        lower_area,
        lower_area,
        receiver.outline_layer,
        frozenset({id(axis)}),
        None,
        top,
        solid,
        (toe,),
        (course,),
        ground_pavement=cut.intersection(footprint),
        edge_markings=True,
        deck_seams=(seam,),
    )
    return FittedRoadConnection(
        road,
        (RoadDeckContact(receiver.outline_id, receiver.outline_layer, fill, seam),),
    )


def fit_road_between_decks(
    axis, tags, departure, receiver, ground, *, occupied, lower=(), upper=()
):
    width = carriageway_width(tags)
    decks = departure, receiver
    identifiers = tuple((deck.outline_id, deck.outline_layer) for deck in decks)
    if not (
        width is not None
        and axis.geom_type == "LineString"
        and not axis.is_empty
        and axis.is_simple
        and axis.length / PROFILE_SPACING_M + len(axis.coords) <= MAXIMUM_SECTIONS
        and all(outline is not None for outline, _ in identifiers)
        and identifiers[0] != identifiers[1]
        and all(
            deck.pavement.covers(shapely.Point(point))
            for deck, point in zip(decks, (axis.coords[0], axis.coords[-1]))
        )
    ):
        return None
    ribbon = route_area(axis, width)
    deck_space = departure.footprint.union(receiver.footprint)
    footprint = ribbon.difference(deck_space)
    course = axis.difference(deck_space)
    fills = tuple(ribbon.intersection(deck.footprint) for deck in decks)
    seams = tuple(ribbon.intersection(deck.footprint.boundary) for deck in decks)
    if (
        footprint.geom_type != "Polygon"
        or course.geom_type != "LineString"
        or any(fill.geom_type != "Polygon" or fill.is_empty for fill in fills)
        or min(seam.length for seam in seams) < width - CONTACT_TOLERANCE_M
        or footprint.intersection(occupied).area > 1e-6
    ):
        return None
    lower, upper = tuple(lower), tuple(upper)
    lower_area = _clearance_area(footprint, lower)

    def height(xy):
        points = shapely.points(xy)
        start, end = (shapely.distance(points, seam) for seam in seams)
        mix = start / (start + end)
        return (1 - mix) * departure.height(xy) + mix * receiver.height(xy)

    try:
        surface = patch_mesh(footprint, height, np.asarray(axis.coords[0]), 2.0)
        top = fit_bridge_surface(
            surface,
            (course,),
            np.array([GRADE_LIMITS[tags["class"]]]),
            seams,
            (),
            (),
            ground,
            ground.source,
            clearance_floors=lower,
            clearance_ceilings=upper,
            limit_grade_change=True,
            optimize=False,
        )
        if top is None:
            return None
        solid = close_surface(top, SLAB_DEPTH)
    except (ValueError, shapely.GEOSException):
        return None
    road = RoadBridgeNetwork(
        footprint,
        lower_area,
        lower_area,
        receiver.outline_layer,
        frozenset({id(axis)}),
        None,
        top,
        solid,
        (),
        (course,),
        edge_markings=True,
        deck_seams=seams,
    )
    return FittedRoadConnection(
        road,
        tuple(
            RoadDeckContact(*identifier, fill, seam)
            for identifier, fill, seam in zip(identifiers, fills, seams, strict=True)
        ),
    )


def fit_road_between_ground_ports(
    axis,
    tags,
    ground,
    road_height,
    *,
    cut_lengths_m,
    cut_depth_m,
    occupied,
    channel=(),
    lower=(),
    upper=(),
    replaces=None,
):
    width = carriageway_width(tags)
    layout = plan_road_span(axis, width, cut_lengths_m)
    if layout is None:
        return None
    return fit_road_span(
        layout,
        tags,
        ground,
        road_height,
        cut_depth_m=cut_depth_m,
        occupied=occupied,
        channel=channel,
        lower=lower,
        upper=upper,
        replaces=replaces,
    )


def _span_axis(axis):
    return (
        axis.geom_type == "LineString"
        and not axis.is_empty
        and axis.is_simple
        and not axis.is_ring
        and len(axis.coords) <= MAXIMUM_SECTIONS
        and axis.length <= PROFILE_SPACING_M * MAXIMUM_SECTIONS
    )


def _span_deck_seat(axis, ribbon, deck, endpoint, width):
    if deck.outline_id is None or not deck.pavement.covers(
        shapely.Point(axis.coords[endpoint])
    ):
        return None
    fill = ribbon.intersection(deck.footprint)
    seam = ribbon.intersection(deck.footprint.boundary)
    course = axis.difference(deck.footprint)
    if (
        fill.geom_type != "Polygon"
        or course.geom_type != "LineString"
        or seam.length < width - CONTACT_TOLERANCE_M
    ):
        return None
    return (
        course,
        ribbon.difference(deck.footprint),
        (deck, RoadDeckContact(deck.outline_id, deck.outline_layer, fill, seam)),
    )


def plan_road_span(axis, width, cut_lengths_m, *, feeders=(), deck_ends=(None, None)):
    if not (
        width is not None
        and np.isfinite(width)
        and width > 0
        and _span_axis(axis)
        and len(cut_lengths_m) == 2
        and len(deck_ends) == 2
        and np.isfinite(cut_lengths_m).all()
        and all(
            span == 0 if deck is not None else span > 0
            for span, deck in zip(cut_lengths_m, deck_ends, strict=True)
        )
        and sum(cut_lengths_m) < axis.length
    ):
        return None
    cuts, ground_edges, deck_joins = [], [], []
    ground_widths = []
    course, ribbon = axis, route_area(axis, width)
    for index, (deck, cut_length) in enumerate(
        zip(deck_ends, cut_lengths_m, strict=True)
    ):
        if deck is None:
            approach = axis.reverse() if index else axis
            ground_edges.append(road_tie_edge(approach.reverse(), width))
            ground_widths.append(width)
            cuts.append(route_area(substring(approach, 0.0, cut_length), 2 * width))
        else:
            seat = _span_deck_seat(course, ribbon, deck, -1 if index else 0, width)
            if seat is None:
                return None
            course, ribbon, contact = seat
            deck_joins.append(contact)
    areas, axes = [ribbon], [course]
    for feeder in feeders:
        course = feeder.axis
        arm_width = width if feeder.width is None else feeder.width
        if not (
            _span_axis(course)
            and np.isfinite(feeder.cut_length_m)
            and np.isfinite(arm_width)
            and arm_width > 0
            and 0 <= feeder.receiving_axis < len(axes)
        ):
            return None
        receiver = axes[feeder.receiving_axis]
        mouth = shapely.Point(course.coords[-1])
        station = receiver.project(mouth)
        contact = mouth.buffer(CONTACT_TOLERANCE_M)
        if (
            mouth.distance(receiver) > CONTACT_TOLERANCE_M
            or not 0 < station < receiver.length
            or any(
                not arm.intersection(course).difference(contact).is_empty
                for arm in axes
            )
            or not 0 <= feeder.cut_length_m < course.length
        ):
            return None
        ribbon = route_area(course, arm_width)
        if feeder.deck is None:
            ground_edges.append(road_tie_edge(shapely.reverse(course), arm_width))
            ground_widths.append(arm_width)
            if feeder.cut_length_m > 0:
                cuts.append(
                    route_area(substring(course, 0, feeder.cut_length_m), 2 * arm_width)
                )
        else:
            if feeder.cut_length_m:
                return None
            seat = _span_deck_seat(course, ribbon, feeder.deck, 0, arm_width)
            if seat is None:
                return None
            course, ribbon, contact = seat
            deck_joins.append(contact)
        axes.append(course)
        areas.append(ribbon)
    footprint = shapely.union_all(areas)
    if footprint.geom_type != "Polygon" or any(
        edge.length < edge_width - CONTACT_TOLERANCE_M
        for edge, edge_width in zip(ground_edges, ground_widths, strict=True)
    ):
        return None
    return RoadSpanLayout(
        tuple(axes),
        footprint,
        tuple(ground_edges),
        tuple(deck_joins),
        shapely.union_all(cuts),
    )


def grounded_ramp_layouts(deck, carriageways, approaches, extent):
    if (
        not deck.carriageways
        or deck.walks
        or deck.tracks
        or deck.prescribed_profile
        or deck.shore_approaches
        or deck.steel_truss
        or deck.stayed_spans
        or deck.stack_spacing is not None
    ):
        return
    if not deck.carriageways <= carriageways.keys():
        return
    rows = [carriageways[owner] for owner in deck.carriageways]
    axis, tags = min(rows, key=lambda row: row[0].wkb)
    if not tags.get("id") or any(
        other_tags != tags or not geometry.equals_exact(axis, CONTACT_TOLERANCE_M)
        for geometry, other_tags in rows
    ):
        return
    directions = route_directions(tags)
    width = carriageway_width(tags)
    if (
        width is None
        or not tags.get("ramp")
        or tags.get("class") not in GRADE_LIMITS
        or len(directions) != 1
        or axis.geom_type != "LineString"
        or not _span_axis(axis)
    ):
        return
    if directions == (-1,):
        axis = shapely.reverse(axis)
    keys = tuple(map(tuple, np.round(shapely.get_coordinates(axis)[[0, -1]], 6)))
    entry, exit = (approaches.get((deck.outline_layer, key)) for key in keys)
    if not (entry and entry.entry and exit and exit.exit):
        return
    reaches = (DESIGN_TIE_IN_M / 2, DESIGN_TIE_IN_M)
    alignment = {
        "model": "circle",
        "radius_m": 20.0,
        "error_m": 0.025,
        "end_guard_m": width / 2,
        "maximum_shift_m": width,
    }
    for lengths in product(reaches, repeat=2):
        extended = extend_carriageway(
            axis,
            width,
            (entry, exit),
            tie_reaches=dict(zip(keys, lengths, strict=True)),
        )
        if extended is None:
            continue
        raw, _, _, extensions = extended
        if not _span_axis(raw):
            continue
        try:
            points, _ = plan_horizontal_axis(shapely.get_coordinates(raw), alignment)
        except ValueError:
            continue
        course = shapely.LineString(points)
        layout = plan_road_span(
            course, width, tuple(tail.length for tail in extensions)
        )
        if layout is not None and extent.contains_properly(layout.footprint):
            ground_sources = frozenset(
                part.source
                for approach, tail in zip((entry, exit), extensions, strict=True)
                for part in approach.sources
                if part.axis.intersection(tail.buffer(CONTACT_TOLERANCE_M)).length
                > CONTACT_TOLERANCE_M
            )
            yield replace(layout, ground_sources=ground_sources), tags


def ground_port_conflicts(edge, height, maximum_grade):
    points = np.asarray(edge.coords)[:, :2]
    maximum_slope = np.hypot(maximum_grade, BRIDGEHEAD_CROSSFALL)
    return _cross_profile_conflicts(points, height(points), maximum_slope)


def _cross_profile_conflicts(points, elevations, maximum_slope):
    distance = np.linalg.norm(np.diff(points, axis=0), axis=1)
    known = np.isfinite(elevations)
    return np.any(
        (known[:-1] & known[1:])
        & (
            abs(np.diff(np.where(known, elevations, 0)))
            > maximum_slope * distance + 2 * CONTACT_TOLERANCE_M
        )
    )


def _ground_profiles(edges, pavement, grade):
    profiles = []
    index = surface_index(pavement)
    grades = np.broadcast_to(grade, (len(edges),))
    for edge, limit in zip(edges, grades, strict=True):
        profile = pavement_edge_profile(pavement, index, edge)
        if profile is None:
            return None
        points = np.asarray(profile.coords)
        if _cross_profile_conflicts(
            points[:, :2], points[:, 2], np.hypot(limit, BRIDGEHEAD_CROSSFALL)
        ):
            return None
        distance = np.linalg.norm(points[:, :2] - points[0, :2], axis=1)
        profiles.append((shapely.force_2d(profile), distance, points[:, 2]))
    return profiles


def ground_port_stations(axis, width, pavement, maximum_grade, *, refine_start=False):
    """Find cross-sections on built pavement with a usable incoming grade."""
    if (
        width is None
        or not np.isfinite((width, maximum_grade)).all()
        or min(width, maximum_grade) <= 0
        or not _span_axis(axis)
    ):
        return ()
    spacing = max(width / 4, axis.length / MAXIMUM_SECTIONS)
    reach = 3 * APPROACH_SLOPE_SAMPLE_M
    stations = spacing * np.arange(ceil(reach / spacing), ceil(axis.length / spacing))
    if not len(stations):
        return ()
    incoming = np.linspace(-reach, 0, 1 + ceil(reach / spacing))
    paths = (stations[:, None] + incoming).ravel()
    points = shapely.get_coordinates(shapely.line_interpolate_point(axis, paths))
    height = indexed_surface_elevations((pavement.vertices, pavement.triangles))
    elevations = height(points).reshape(len(stations), len(incoming))
    supported = np.isfinite(elevations).all(axis=1)
    elevations = elevations[supported]
    rises = abs(np.diff(elevations, axis=1))
    fits = (rises <= maximum_grade * np.diff(incoming) + CONTACT_TOLERANCE_M).all(
        axis=1
    )

    index = surface_index(pavement)
    candidates = []
    for i in np.flatnonzero(supported)[fits]:
        approach = substring(axis, 0, stations[i])
        profile = pavement_edge_profile(pavement, index, road_tie_edge(approach, width))
        if profile is not None:
            cross = np.asarray(profile.coords)
            if not _cross_profile_conflicts(
                cross[:, :2], cross[:, 2], BRIDGEHEAD_CROSSFALL
            ):
                candidates.append(i)
    if not candidates:
        return ()
    runs = np.split(candidates, 1 + np.flatnonzero(np.diff(candidates) != 1))
    near = runs[0][: 1 + int(2 * width / spacing)] if refine_start else ()
    representatives = (
        i for run in reversed(runs) for i in (run[0], run[len(run) // 2], run[-1])
    )
    return tuple(
        dict.fromkeys(float(stations[i]) for i in (*reversed(near), *representatives))
    )


def ground_port_combinations(choices, limit):
    if not choices or not all(choices):
        return
    first = (0,) * len(choices)
    pending, seen = [(0, first)], {first}
    for _ in range(limit):
        if not pending:
            break
        cost, current = heappop(pending)
        yield tuple(values[i] for values, i in zip(choices, current, strict=True))
        for arm, values in enumerate(choices):
            candidate = (*current[:arm], current[arm] + 1, *current[arm + 1 :])
            if candidate[arm] < len(values) and candidate not in seen:
                seen.add(candidate)
                heappush(pending, (cost + 1, candidate))


def _span_surface(footprint, contact_height, origin, breaks):
    spacing = 2.0
    for offset in (np.zeros(2), np.array([0.5, 0.5]), np.array([0.25, 0.75])):
        mesh = patch_mesh(
            footprint, contact_height, origin + spacing * offset, spacing, breaks=breaks
        )
        panels = shapely.polygons(mesh.vertices[mesh.triangles, :2])
        if (
            shapely.coverage_union_all(panels)
            .buffer(CONTACT_TOLERANCE_M)
            .covers(footprint)
        ):
            return mesh
    return None


def _junction_grade_tracks(layout, surface, road_height):
    index = surface_index(surface)
    tracks = []
    for arm, edge in zip(layout.ground_arms, layout.ground_edges, strict=True):
        approach = arm.course.reverse()
        at = arm.course.interpolate(arm.tie_m).coords[0]
        outside = route_area(arm.course, arm.width).difference(layout.footprint)
        outside = outside.buffer(CONTACT_TOLERANCE_M)
        active = tuple(
            (rows, bias)
            for rows, bias in fixed_join_curvature(
                approach,
                edge,
                at,
                arm.width,
                surface,
                road_height,
                outside.covers,
                index=index,
            )
            if np.isfinite(bias).all()
        )
        if len(active) != 2 * TRACKS_PER_SIDE + 1:
            return None
        tracks.extend(active)
    return tuple(tracks)


def prepare_road_span(
    layout,
    tags,
    ground,
    road_height,
    *,
    cut_depth_m,
    occupied,
    ground_pavement=None,
    channel=(),
    lower=(),
    upper=(),
    coupled_lower=None,
):
    footprint = layout.footprint
    if (
        not np.isfinite(cut_depth_m)
        or cut_depth_m < 0
        or footprint.intersection(occupied).area > 1e-6
    ):
        return None
    grade = GRADE_LIMITS[tags["class"]]
    arms = layout.ground_arms
    arm_grades = tuple(arm.grade for arm in arms)
    ground_edges = layout.ground_edges
    profiles = []
    if ground_pavement is not None:
        profiles = _ground_profiles(ground_edges, ground_pavement, arm_grades or grade)
        if profiles is None:
            return None
        ground_edges = tuple(edge for edge, _, _ in profiles)
    elif any(
        footprint.covers(edge) and ground_port_conflicts(edge, road_height, grade)
        for edge in ground_edges
    ):
        return None
    channel, lower, upper = tuple(channel), tuple(lower), tuple(upper)
    lower_area = _clearance_area(footprint, lower)
    if coupled_lower is not None:
        lower_area = lower_area.union(footprint.intersection(coupled_lower))
    protected = lower_area.union(_clearance_area(footprint, channel))
    cut = layout.cuts.difference(protected.union(occupied))
    contacts = shapely.union_all(ground_edges)
    anchors = (
        *ground_edges,
        *(contact.edge for _, contact in layout.deck_joins),
    )

    def contact_height(xy):
        points = shapely.points(xy)
        z = ground.height(xy)
        if profiles:
            for edge, distance, heights in profiles:
                selected = shapely.dwithin(points, edge, CONTACT_TOLERANCE_M)
                station = shapely.line_locate_point(edge, points[selected])
                z[selected] = np.interp(station, distance, heights)
        else:
            at_ground = shapely.dwithin(points, contacts, CONTACT_TOLERANCE_M)
            z[at_ground] = road_height(xy[at_ground])
        for deck, contact in layout.deck_joins:
            selected = shapely.dwithin(points, contact.edge, CONTACT_TOLERANCE_M)
            z[selected] = deck.height(xy[selected])
        return z

    try:
        surface = _span_surface(
            footprint,
            contact_height,
            np.asarray(layout.axes[0].coords[0]),
            (
                cut.boundary.intersection(footprint),
                *(edge for edge, _, _ in profiles),
                *layout.span_seams,
            ),
        )
    except (ValueError, shapely.GEOSException):
        return None
    if surface is None or not np.isfinite(surface.vertices).all():
        return None
    layout = replace(layout, ground_edges=ground_edges)
    tracks = _junction_grade_tracks(layout, surface, road_height) if arms else ()
    if tracks is None:
        return None
    return RoadSpanSurface(
        layout,
        RoadSurface(
            surface,
            layout.axes,
            anchors,
            np.asarray((grade, *arm_grades))
            if arms
            else np.full(len(layout.axes), grade),
            cut_depth_m,
            cut,
            (*lower, *channel),
            upper,
        ),
        lower_area,
        protected,
        tracks,
    )


def fit_road_span(
    layout,
    tags,
    ground,
    road_height,
    *,
    cut_depth_m,
    occupied,
    ground_pavement=None,
    channel=(),
    lower=(),
    upper=(),
    replaces=None,
):
    if layout.span_seams:
        return None
    span = prepare_road_span(
        layout,
        tags,
        ground,
        road_height,
        cut_depth_m=cut_depth_m,
        occupied=occupied,
        ground_pavement=ground_pavement,
        channel=channel,
        lower=lower,
        upper=upper,
    )
    if span is None:
        return None
    return fit_prepared_road_span(span, tags.get("layer", 1), ground, replaces=replaces)


def fit_prepared_road_span(
    span, layer, ground, *, replaces=None, deadline=None, walk_opening=None
):
    if span.layout.span_seams:
        return None
    profile = span.profile
    passage = None

    def fit_with_passage(problem, stop):
        nonlocal passage
        walk, separation = walk_opening
        covered = walk.footprint.intersection(span.layout.footprint)
        pair = fit_walk_network_opening(
            span.with_join_curvature(problem), walk, covered, separation, stop
        )
        if pair is None:
            return None
        top, passage = pair
        return top

    baseline_solver = span.solve_with_fixed_grades if span.grade_tracks else None
    if walk_opening is not None:
        baseline_solver = fit_with_passage
    try:
        top = fit_bridge_surface(
            profile.pavement,
            profile.axes,
            profile.grade_limits,
            profile.anchors,
            (),
            (),
            ground,
            ground.source,
            clearance_floors=profile.clearance_floors,
            clearance_ceilings=profile.clearance_ceilings,
            terrain_relief_m=profile.ground_relief_m,
            terrain_relief_area=profile.terrain_relief_area,
            limit_grade_change=True,
            optimize=False,
            deadline=deadline,
            baseline_solver=baseline_solver,
        )
    except (ValueError, shapely.GEOSException):
        return None
    if top is None:
        return None
    connection = span.connection(
        top, span.layout.clearance_layer(layer), replaces=replaces
    )
    if connection is not None and passage is not None:
        connection = replace(
            connection, road=replace(connection.road, lower_walk_network=passage)
        )
    return connection
