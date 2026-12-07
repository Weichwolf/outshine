"""Fit an authored road approach to an existing bridge carriageway."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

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
class RoadDeckConnection:
    parent_outline: int
    road: RoadBridgeNetwork
    joined_pavement: shapely.Polygon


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
    lower_area = footprint.intersection(
        shapely.union_all([area for _, area, _ in lower])
    )
    upper_area = shapely.union_all([area for _, area, _ in upper])
    if lower_area.intersection(upper_area).area > 1e-6:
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
    return RoadDeckConnection(receiver.outline_id, road, fill)
