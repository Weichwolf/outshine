"""Find a route endpoint and two supported door landings for a passenger car."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.rail_parameters import MAXIMUM_RAIL_GRADE
from outshine.architecture.transport.rail_vehicle import (
    CAR_LENGTH_M,
    CAR_MARGIN_M,
    CAR_WIDTH_M,
    PIVOT_SPACING_M,
    car_poses,
    stopped_floor,
)
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .rail_station import BOARDING_HEIGHT_M

DOOR_WIDTH_M = 1.2
STEP_REACH_M = 0.4
BOARDING_SAMPLE_M = 0.5
MAXIMUM_BOARDING_ERROR_M = 0.15


@dataclass(frozen=True, slots=True)
class BoardingStop:
    track_point: tuple[float, float]
    car: shapely.Polygon
    doors: np.ndarray
    landings: np.ndarray
    suspension_m: tuple[float, float] = (0.0, 0.0)


def _spans_door(edges, door, landing, across):
    """Require a connected lip across the opening within the normal step reach."""
    near = door + [-across, across]
    far = landing + [across, -across]
    reach = shapely.Polygon(np.vstack((near, far)))
    contact = shapely.line_merge(edges.intersection(reach))
    return any(
        line.dwithin(shapely.LineString([near[0], far[1]]), CONTACT_TOLERANCE_M)
        and line.dwithin(shapely.LineString([near[1], far[0]]), CONTACT_TOLERANCE_M)
        for line in shapely.get_parts(contact)
    )


def boarding_stop(
    platform, axis, surface, *, door_width=DOOR_WIDTH_M, step_reach=STEP_REACH_M
):
    """Find a two-door stop for the reference car on a fitted track."""
    if door_width <= 0 or step_reach <= 0:
        raise ValueError("positive door width and step reach required")
    if axis.length < CAR_LENGTH_M or not platform.boarding_edges:
        return None
    if not axis.dwithin(platform.footprint, CAR_WIDTH_M / 2 + step_reach):
        return None
    cars, rear, chord = car_poses(
        shapely.remove_repeated_points(axis),
        length=CAR_LENGTH_M,
        width=CAR_WIDTH_M,
        pivot_spacing=PIVOT_SPACING_M,
        step=BOARDING_SAMPLE_M,
        anchor=platform.boarding_anchor,
    )
    clearance = shapely.distance(cars, platform.footprint)
    near = (clearance >= CAR_MARGIN_M) & (clearance <= step_reach)
    if not near.any():
        return None
    cars, rear, chord = cars[near], rear[near], chord[near]
    pivots = np.stack([rear, rear + chord], axis=1)
    along = chord / PIVOT_SPACING_M
    normal = along[:, ::-1] * [-1, 1]
    edges = shapely.union_all(platform.boarding_edges)
    # Compare both sides at the actual pivot chord. The worst door
    # determines the step, then prefer the centre of the boarding run.
    side = np.stack((normal, -normal), axis=1)
    doors = pivots[:, None] + side[:, :, None] * (CAR_WIDTH_M / 2)
    reachable = shapely.dwithin(shapely.points(doors), edges, step_reach)
    pose, hand = np.nonzero(reachable.all(axis=2))
    if not len(pose):
        return None
    out = side[pose, hand]
    doors = doors[pose, hand]
    landings = doors + step_reach * out[:, None]
    floor = surface.partition_heights(pivots[pose].reshape(-1, 2)).reshape(-1, 2)
    floor = floor + RAIL_TOP_ABOVE_BED + BOARDING_HEIGHT_M
    levels = platform.heights(landings.reshape(-1, 2)).reshape(-1, 2)
    error = np.max(np.abs(levels - floor), axis=1)
    centre = np.asarray(platform.boarding_anchor or edges.centroid.coords[0])
    centres = rear[pose] + chord[pose] / 2
    distance = np.linalg.norm(centres - centre, axis=1)
    # Ignore sub-sample height gains that would move a stop to the far end.
    resolution = MAXIMUM_RAIL_GRADE * BOARDING_SAMPLE_M
    best = np.min(error, where=np.isfinite(error), initial=np.inf)
    for i in np.lexsort((distance, np.maximum(error, best + resolution))):
        if not error[i] <= MAXIMUM_BOARDING_ERROR_M:
            continue
        across = along[pose[i]] * (door_width / 2)
        depth = door_width * out[i]
        pads = shapely.polygons(
            landings[i, :, None] + [-across, across, across + depth, -across + depth]
        )
        if not shapely.covers(platform.footprint, pads).all():
            continue
        if not all(
            _spans_door(edges, door, landing, across)
            for door, landing in zip(doors[i], landings[i], strict=True)
        ):
            continue
        fitted = stopped_floor(floor[i], levels[i], max_grade=MAXIMUM_RAIL_GRADE)
        if fitted is None:
            continue
        station = axis.project(shapely.Point(centres[i]))
        return BoardingStop(
            axis.interpolate(station).coords[0],
            cars[pose[i]],
            np.c_[doors[i], fitted],
            np.c_[landings[i], levels[i]],
            tuple(fitted - floor[i]),
        )
    return None
