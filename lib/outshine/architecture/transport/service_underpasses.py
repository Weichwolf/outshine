"""Fit a paved underpass where the existing surface leaves too little headroom."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.terrain.ground_surface import at_grade_width, route_area

from .bridge_junctions import BridgeJunction, patch_mesh
from .deck_clearance import SLAB_DEPTH
from .rail_parameters import TRAM_BED_WIDTH_M
from .retaining_contacts import retaining_heights, split_retaining_edges
from .road_grades import GRADE_LIMITS
from .stacked_road_profiles import RoadOpening, RoadSurface, fit_stacked_road_profiles
from .surface import _sorted_boundary

PAVEMENT_SPACING_M = 1.5
CLEARANCE_RESERVE_M = 0.15
SEAM_TOLERANCE_M = 2e-6


@dataclass(frozen=True, slots=True)
class ServiceUnderpass:
    deck: Mesh
    pavement: BridgeJunction
    retaining_edges: tuple[np.ndarray, np.ndarray]


def _road_end(axis, width):
    point, following = np.asarray(axis.coords)[:2]
    forward = following - point
    side = forward[::-1] * [1, -1] / np.linalg.norm(forward)
    return shapely.LineString(point + np.outer([-width / 2, width / 2], side))


def _crossing_road(upper, opening, features):
    for geometry, tags in features:
        if (
            tags.get("class") not in GRADE_LIMITS
            or (width := at_grade_width(tags)) is None
        ):
            continue
        for axis in shapely.get_parts(geometry):
            points = upper.intersection(axis).intersection(opening)
            if points.geom_type != "Point" or points.is_empty:
                continue
            station = axis.project(points)
            if SEAM_TOLERANCE_M < station < axis.length - SEAM_TOLERANCE_M:
                yield geometry, tags, axis, width, points


def _reserved_transport(area, chosen, features):
    for geometry, tags in features:
        if geometry is chosen:
            continue
        width = at_grade_width(tags)
        if tags.get("class") in {"rail", "transit"}:
            width = 2 * TRAM_BED_WIDTH_M
        if width and geometry.dwithin(area, width / 2):
            yield route_area(geometry, width)


def _retaining_edges(pavement, ground):
    edge = pavement.vertices[_sorted_boundary(pavement.triangles)]
    return retaining_heights(split_retaining_edges(edge, ground.index), ground.height)


def fit_service_underpass(layout, lower, features, ground, source, protected):
    if len(layout.axes) != 1 or len(lower) != 1:
        return None
    crossing, clearance, _ = lower[0]
    crossings = tuple(_crossing_road(layout.axes[0], crossing, features))
    if len(crossings) != 1:
        return None
    geometry, tags, lower_axis, width, contact = crossings[0]
    grade = GRADE_LIMITS[tags["class"]]
    distance = clearance + SLAB_DEPTH + CLEARANCE_RESERVE_M
    reach = distance / grade
    station = lower_axis.project(contact)
    if min(station, lower_axis.length - station) < reach:
        return None
    axis = substring(lower_axis, station - reach, station + reach)
    area = route_area(axis, width)
    if not protected.disjoint(area):
        return None
    if any(
        area.intersection(other).area > 1e-6
        for other in _reserved_transport(area, geometry, features)
    ):
        return None
    ground = ground.covering(area.union(layout.footprint), PAVEMENT_SPACING_M)
    if ground is None:
        return None

    try:
        upper = patch_mesh(
            layout.footprint, ground.height, np.zeros(2), PAVEMENT_SPACING_M
        )
        pavement = patch_mesh(area, ground.height, np.zeros(2), PAVEMENT_SPACING_M)
        roads = (
            RoadSurface(upper, layout.axes, layout.anchors, layout.grades, 0.0),
            RoadSurface(
                pavement,
                (axis,),
                (_road_end(axis, width), _road_end(axis.reverse(), width)),
                np.array([grade]),
                clearance,
            ),
        )
        opening = RoadOpening(0, 1, area.intersection(layout.footprint), distance)
        fitted = fit_stacked_road_profiles(roads, (opening,), ground, source)
    except (ValueError, shapely.GEOSException):
        return None
    if fitted is None:
        return None
    deck, lower_pavement = fitted
    contacts = _retaining_edges(lower_pavement, ground)
    if contacts is None:
        return None
    return ServiceUnderpass(
        deck,
        BridgeJunction(area, lower_pavement),
        contacts,
    )
