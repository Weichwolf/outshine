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
from .viaducts import SLAB_DEPTH


@dataclass(frozen=True, slots=True)
class RoadDeckContact:
    outline_id: int
    pavement: shapely.Polygon
    edge: shapely.Geometry


@dataclass(frozen=True, slots=True)
class FittedRoadConnection:
    road: RoadBridgeNetwork
    contacts: tuple[RoadDeckContact, ...]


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
    if not (
        width is not None
        and axis.geom_type == "LineString"
        and not axis.is_empty
        and axis.is_simple
        and not axis.is_ring
        and axis.length / PROFILE_SPACING_M + len(axis.coords) <= MAXIMUM_SECTIONS
        and len(cut_lengths_m) == 2
        and np.isfinite((*cut_lengths_m, cut_depth_m)).all()
        and min(cut_lengths_m) > 0
        and sum(cut_lengths_m) < axis.length
        and cut_depth_m >= 0
    ):
        return None
    footprint = route_area(axis, width)
    if footprint.geom_type != "Polygon" or footprint.intersection(occupied).area > 1e-6:
        return None

    lower_area = _clearance_area(footprint, lower)
    if upper and lower_area.intersection(_clearance_area(footprint, upper)).area > 1e-6:
        return None
    protected = lower_area.union(_clearance_area(footprint, channel))
    start, stop = cut_lengths_m
    cut = route_area(substring(axis, 0, start), 2 * width).union(
        route_area(substring(axis, axis.length - stop, axis.length), 2 * width)
    )
    cut = cut.difference(protected.union(occupied))
    ends = road_tie_edge(shapely.reverse(axis), width), road_tie_edge(axis, width)
    if min(edge.length for edge in ends) < width - CONTACT_TOLERANCE_M:
        return None
    contacts = shapely.union_all(ends)

    def contact_height(xy):
        anchors = shapely.dwithin(shapely.points(xy), contacts, CONTACT_TOLERANCE_M)
        z = ground.height(xy)
        z[anchors] = road_height(xy[anchors])
        return z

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
            (axis,),
            np.array([GRADE_LIMITS[tags["class"]]]),
            ends,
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
        frozenset({id(axis)}),
        replaces,
        top,
        solid,
        ends,
        (axis,),
        edge_markings=True,
        ground_pavement=polygonal_area(cut.intersection(footprint)),
    )
    return FittedRoadConnection(road, ())
