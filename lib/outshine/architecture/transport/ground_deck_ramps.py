"""Fit a ground approach and ramp to a directed receiving deck."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.polygons import polygonal_area, polygons
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import route_area

from .bridge_approaches import DESIGN_TIE_IN_M, road_tie_in
from .bridge_junctions import patch_mesh
from .deck_clearance import SLAB_DEPTH
from .horizontal import plan_horizontal_axis
from .road_deck_connection import FittedRoadConnection, fit_road_deck_connection
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_class import route_directions
from .viaducts import DEFAULT_ROAD_CLEARANCE_M, Viaduct, viaduct_columns

GROUND_APPROACH_CANDIDATES = 4


@dataclass(frozen=True, slots=True)
class GroundDeckRamp:
    starter: shapely.LineString
    ground_tags: dict
    connection: FittedRoadConnection
    receiver: Viaduct
    toward_deck: bool


@dataclass(frozen=True, slots=True)
class GroundDeckRampDraft:
    ramp: GroundDeckRamp
    fit: Callable[..., FittedRoadConnection | None]


def _ramp_axis(joint, width):
    ground = shapely.LineString(joint.ground.points)
    handoff = road_tie_in(ground, width, 5 * width)
    if handoff is None:
        return None
    course = joint.receiver.axis
    if not joint.toward_deck:
        course = course.reverse()
    seat_distance = joint.receiver.unsupported_m + 4 * width
    if seat_distance >= course.length:
        return None
    knots = np.array(
        [
            *handoff.coords[:0:-1],
            *joint.axis.coords,
            course.interpolate(seat_distance).coords[0],
        ]
    )
    try:
        axis, _ = plan_horizontal_axis(
            knots,
            {
                "model": "circle",
                "radius_m": 22.5,
                "error_m": 0.025,
                "end_guard_m": width / 2,
                "maximum_shift_m": width,
            },
        )
    except ValueError:
        return None
    return shapely.LineString(axis)


def _starter_stations(axis, mouth, width, crossings):
    distances = {mouth + width}
    for crossing in crossings:
        for part in polygons(crossing):
            points = shapely.get_coordinates(part)
            end = shapely.line_locate_point(axis, shapely.points(points)).max()
            if mouth < end < mouth + DESIGN_TIE_IN_M:
                distances.add(float(end + width / 2))
    return sorted(distances)


def _receiving_deck(deck, axis, joint_station, width, setback):
    recess = route_area(
        substring(axis, max(0, joint_station - setback), joint_station),
        width + 2 * SLAB_DEPTH,
    )
    protected = shapely.union_all(
        [
            deck.pavement,
            deck.lane_space,
            deck.concrete_approach,
            *(walk for _, walk in deck.walks),
        ]
    )
    recess = recess.difference(protected)
    columns = tuple(viaduct_columns(deck))
    if any(recess.intersects(column) for _, column in columns):
        return None
    footprint = polygonal_area(deck.footprint.difference(recess))
    return replace(deck, footprint=footprint, supports=columns)


def _overhead(ribbon, ramp, decks, joint):
    roofs = []
    for deck in decks:
        if deck is joint.receiver.deck:
            continue
        for overlap in polygons(polygonal_area(ribbon.intersection(deck.footprint))):
            if deck.outline_layer < joint.tags["layer"]:
                return None
            roof = patch_mesh(overlap, deck.soffit, ramp.coords[0], 2.0)
            roofs.append((roof, overlap, DEFAULT_ROAD_CLEARANCE_M))
    return roofs


def fit_ground_deck_ramp(joint, receiver, ground, extent, decks, reservations):
    width = carriageway_width(joint.tags)
    if width is None or any(
        (
            receiver.stack_spacing,
            receiver.tracks,
            receiver.shore_approaches,
            receiver.stayed_spans,
            receiver.steel_truss,
        )
    ):
        return None
    axis = _ramp_axis(joint, width)
    if axis is None or not axis.is_simple:
        return None
    footprint = route_area(axis, width)
    if not extent.covers(footprint):
        return None
    floors, crossings, ground_exclusions, unknown_volumes = reservations(footprint)
    mouth = axis.project(shapely.Point(joint.axis.coords[0]))
    joint_station = axis.project(shapely.Point(joint.axis.coords[-1]))
    crossings = tuple(crossings)
    lower_crossings = shapely.union_all(crossings)
    minimum_recess = (SLAB_DEPTH + DEFAULT_ROAD_CLEARANCE_M) / GRADE_LIMITS[
        joint.tags["class"]
    ]
    tested_starters = 0
    for start in _starter_stations(axis, mouth, width, crossings):
        starter = substring(axis, 0, start)
        if (
            route_area(starter, width).intersection(ground_exclusions).area
            > CONTACT_TOLERANCE_M
        ):
            continue
        ramp = substring(axis, start, axis.length)
        if ramp.length <= 2 * width:
            continue
        cut_length = 2 * width
        cut = route_area(substring(ramp, 0, cut_length), 2 * width)
        if cut.intersection(lower_crossings).area > CONTACT_TOLERANCE_M:
            continue
        ribbon = route_area(ramp, width)
        overhead = _overhead(ribbon, ramp, decks, joint)
        if overhead is None:
            continue
        if tested_starters == GROUND_APPROACH_CANDIDATES:
            break
        tested_starters += 1
        for recess in (
            0,
            1.25 * minimum_recess,
            1.5 * minimum_recess,
            2 * minimum_recess,
        ):
            revised = (
                _receiving_deck(receiver, axis, joint_station, width, recess)
                if recess
                else receiver
            )
            if revised is None:
                continue
            fit = partial(
                fit_road_deck_connection,
                ramp,
                joint.tags,
                revised,
                ground,
                cut_length_m=cut_length,
                cut_depth_m=SLAB_DEPTH,
                occupied=unknown_volumes,
                lower=floors,
                upper=overhead,
            )
            connection = fit(ground.source.height)
            if connection is not None:
                (direction,) = route_directions(joint.tags)
                if (direction > 0) != joint.toward_deck:
                    starter = starter.reverse()
                tags = {
                    key: value
                    for key, value in joint.tags.items()
                    if key not in {"layer", "brunnel"}
                }
                return GroundDeckRampDraft(
                    GroundDeckRamp(
                        starter, tags, connection, revised, joint.toward_deck
                    ),
                    fit,
                )
    return None
