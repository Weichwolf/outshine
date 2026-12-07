"""Fit authored road connections with ground or bridge contacts."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import route_area

from .bridge_approaches import road_tie_edge
from .bridge_junctions import patch_mesh
from .bridge_passages import PROFILE_SPACING_M
from .buried_road import MAXIMUM_SECTIONS
from .road_bridge_networks import RoadBridgeNetwork, fit_bridge_surface
from .road_grades import GRADE_LIMITS, carriageway_width
from .surface import close_surface
from .viaducts import SLAB_DEPTH, Viaduct


@dataclass(frozen=True, slots=True)
class RoadDeckContact:
    outline_id: int
    pavement: shapely.Polygon
    edge: shapely.Geometry


@dataclass(frozen=True, slots=True)
class FittedRoadConnection:
    road: RoadBridgeNetwork
    contacts: tuple[RoadDeckContact, ...]


@dataclass(frozen=True, slots=True)
class RoadFeeder:
    axis: shapely.LineString
    cut_length_m: float = 0.0
    deck: Viaduct | None = None


@dataclass(frozen=True, slots=True)
class RoadSpanLayout:
    axes: tuple[shapely.LineString, ...]
    footprint: shapely.Polygon
    ground_edges: tuple[shapely.LineString, ...]
    deck_joins: tuple[tuple[Viaduct, RoadDeckContact], ...]
    cuts: shapely.Geometry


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
    lower=(),
    upper=(),
):
    width = carriageway_width(tags)
    if not (
        width is not None
        and axis.geom_type == "LineString"
        and not axis.is_empty
        and axis.is_simple
        and receiver.outline_id is not None
        and receiver.pavement.covers(shapely.Point(axis.coords[-1]))
        and not receiver.footprint.intersects(shapely.Point(axis.coords[0]))
        and 0 < cut_length_m < axis.length
        and axis.length / PROFILE_SPACING_M + len(axis.coords) <= MAXIMUM_SECTIONS
        and np.isfinite(cut_depth_m)
        and cut_depth_m >= 0
    ):
        return None
    ribbon = route_area(axis, width)
    fill = ribbon.intersection(receiver.footprint)
    footprint = ribbon.difference(receiver.footprint)
    course = axis.difference(receiver.footprint)
    toe = road_tie_edge(shapely.reverse(axis), width)
    seam = ribbon.intersection(receiver.footprint.boundary)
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
    if upper and lower_area.intersection(_clearance_area(footprint, upper)).area > 1e-6:
        return None

    def contact_height(xy):
        on_ground, on_deck = (
            shapely.dwithin(shapely.points(xy), edge, CONTACT_TOLERANCE_M)
            for edge in (toe, seam)
        )
        z = ground.height(xy)
        z[on_ground] = road_height(xy[on_ground])
        z[on_deck] = receiver.height(xy[on_deck])
        return z

    cut = route_area(substring(axis, 0, cut_length_m), 2 * width)
    try:
        surface = patch_mesh(
            footprint,
            contact_height,
            np.asarray(axis.coords[0]),
            2.0,
            breaks=(cut.boundary.intersection(footprint),),
        )
        if not np.isfinite(surface.vertices).all():
            return None
        top = fit_bridge_surface(
            surface,
            (course,),
            np.array([GRADE_LIMITS[tags["class"]]]),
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
        (toe, seam),
        (course,),
        ground_pavement=cut.intersection(footprint),
        edge_markings=True,
    )
    return FittedRoadConnection(
        road, (RoadDeckContact(receiver.outline_id, fill, seam),)
    )


def fit_road_between_decks(
    axis, tags, departure, receiver, ground, *, occupied, lower=(), upper=()
):
    width = carriageway_width(tags)
    decks = departure, receiver
    identifiers = tuple(deck.outline_id for deck in decks)
    if not (
        width is not None
        and axis.geom_type == "LineString"
        and not axis.is_empty
        and axis.is_simple
        and axis.length / PROFILE_SPACING_M + len(axis.coords) <= MAXIMUM_SECTIONS
        and None not in identifiers
        and identifiers[0] != identifiers[1]
        and departure.outline_layer == receiver.outline_layer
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
    if upper and lower_area.intersection(_clearance_area(footprint, upper)).area > 1e-6:
        return None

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
        seams,
        (course,),
        edge_markings=True,
    )
    return FittedRoadConnection(
        road,
        tuple(
            RoadDeckContact(*item)
            for item in zip(identifiers, fills, seams, strict=True)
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
        and axis.length / PROFILE_SPACING_M + len(axis.coords) <= MAXIMUM_SECTIONS
    )


def plan_road_span(axis, width, cut_lengths_m, *, feeders=()):
    if not (
        width is not None
        and np.isfinite(width)
        and width > 0
        and _span_axis(axis)
        and len(cut_lengths_m) == 2
        and np.isfinite(cut_lengths_m).all()
        and min(cut_lengths_m) > 0
        and sum(cut_lengths_m) < axis.length
    ):
        return None
    start, stop = cut_lengths_m
    cuts = [
        route_area(substring(axis, 0, start), 2 * width),
        route_area(substring(axis, axis.length - stop, axis.length), 2 * width),
    ]
    ground_edges = [
        road_tie_edge(shapely.reverse(axis), width),
        road_tie_edge(axis, width),
    ]
    areas, axes, deck_joins = [route_area(axis, width)], [axis], []
    for feeder in feeders:
        course = feeder.axis
        if not _span_axis(course) or not np.isfinite(feeder.cut_length_m):
            return None
        mouth = shapely.Point(course.coords[-1])
        station = axis.project(mouth)
        if (
            mouth.distance(axis) > CONTACT_TOLERANCE_M
            or not 0 < station < axis.length
            or not axis.intersection(course)
            .difference(mouth.buffer(CONTACT_TOLERANCE_M))
            .is_empty
            or not 0 <= feeder.cut_length_m < course.length
        ):
            return None
        ribbon = route_area(course, width)
        if feeder.deck is None:
            ground_edges.append(road_tie_edge(shapely.reverse(course), width))
            if feeder.cut_length_m > 0:
                cuts.append(
                    route_area(substring(course, 0, feeder.cut_length_m), 2 * width)
                )
        else:
            deck = feeder.deck
            if (
                deck.outline_id is None
                or feeder.cut_length_m
                or not deck.pavement.covers(shapely.Point(course.coords[0]))
            ):
                return None
            fill = ribbon.intersection(deck.footprint)
            seam = ribbon.intersection(deck.footprint.boundary)
            ribbon = ribbon.difference(deck.footprint)
            course = course.difference(deck.footprint)
            if (
                fill.geom_type != "Polygon"
                or course.geom_type != "LineString"
                or seam.length < width - CONTACT_TOLERANCE_M
            ):
                return None
            deck_joins.append((deck, RoadDeckContact(deck.outline_id, fill, seam)))
        axes.append(course)
        areas.append(ribbon)
    footprint = shapely.union_all(areas)
    if (
        footprint.geom_type != "Polygon"
        or min(edge.length for edge in ground_edges) < width - CONTACT_TOLERANCE_M
    ):
        return None
    return RoadSpanLayout(
        tuple(axes),
        footprint,
        tuple(ground_edges),
        tuple(deck_joins),
        shapely.union_all(cuts),
    )


def fit_road_span(
    layout,
    tags,
    ground,
    road_height,
    *,
    cut_depth_m,
    occupied,
    channel=(),
    lower=(),
    upper=(),
    replaces=None,
):
    footprint = layout.footprint
    if (
        not np.isfinite(cut_depth_m)
        or cut_depth_m < 0
        or footprint.intersection(occupied).area > 1e-6
    ):
        return None
    channel, lower, upper = tuple(channel), tuple(lower), tuple(upper)
    lower_area = _clearance_area(footprint, lower)
    if upper and lower_area.intersection(_clearance_area(footprint, upper)).area > 1e-6:
        return None
    protected = lower_area.union(_clearance_area(footprint, channel))
    cut = layout.cuts.difference(protected.union(occupied))
    contacts = shapely.union_all(layout.ground_edges)
    anchors = (
        *layout.ground_edges,
        *(contact.edge for _, contact in layout.deck_joins),
    )

    def contact_height(xy):
        points = shapely.points(xy)
        at_ground = shapely.dwithin(points, contacts, CONTACT_TOLERANCE_M)
        z = ground.height(xy)
        z[at_ground] = road_height(xy[at_ground])
        for deck, contact in layout.deck_joins:
            selected = shapely.dwithin(points, contact.edge, CONTACT_TOLERANCE_M)
            z[selected] = deck.height(xy[selected])
        return z

    try:
        surface = patch_mesh(
            footprint,
            contact_height,
            np.asarray(layout.axes[0].coords[0]),
            2.0,
            breaks=(cut.boundary.intersection(footprint),),
        )
        if not np.isfinite(surface.vertices).all():
            return None
        top = fit_bridge_surface(
            surface,
            layout.axes,
            np.full(len(layout.axes), GRADE_LIMITS[tags["class"]]),
            anchors,
            (),
            (),
            ground,
            ground.source,
            clearance_floors=(*lower, *channel),
            clearance_ceilings=upper,
            terrain_relief_m=cut_depth_m,
            terrain_relief_area=cut,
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
        protected,
        tags.get("layer", 1),
        frozenset(map(id, layout.axes)),
        replaces,
        top,
        solid,
        anchors,
        layout.axes,
        edge_markings=True,
        ground_pavement=polygonal_area(cut.intersection(footprint)),
    )
    return FittedRoadConnection(
        road, tuple(contact for _, contact in layout.deck_joins)
    )
