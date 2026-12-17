from itertools import product
from math import atan2, hypot, tan

import numpy as np
import shapely

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .route_graph import _attributes
from .service_maneuver import (
    FIRST_TURN_RADIUS_M,
    SWEEP_MARGIN_M,
    VEHICLE_LENGTH_OFFSETS_M,
    VEHICLE_WIDTH_OFFSETS_M,
    fit_service_turn,
)

TURN_RADII_M = FIRST_TURN_RADIUS_M + np.arange(3)
FRONT_M = VEHICLE_LENGTH_OFFSETS_M.max()
REAR_M = -VEHICLE_LENGTH_OFFSETS_M.min()
CORNER_REACH_M = hypot(FRONT_M, VEHICLE_WIDTH_OFFSETS_M.max()) + SWEEP_MARGIN_M


def junction_arms(axis, junction):
    xy = shapely.get_coordinates(axis)
    stations = np.r_[0, np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))]
    at = axis.project(junction)
    centre = np.asarray(junction.coords[0])
    arms = {}
    for sign, points in (
        (-1, xy[stations < at - CONTACT_TOLERANCE_M][-1:]),
        (1, xy[stations > at + CONTACT_TOLERANCE_M][:1]),
    ):
        if len(points):
            vector = points[0] - centre
            reach = np.linalg.norm(vector)
            if reach > CONTACT_TOLERANCE_M:
                arms[sign] = vector / reach, reach
    return arms


def lane_turns(origin, entry, exit, offsets):
    """Fit tangent arcs between signed lane centres within both available arms."""
    inward, approach = entry
    outward, departure = exit
    forward = -inward
    normal = forward[::-1] * [-1, 1]
    sine = normal @ outward
    if abs(sine) < 1e-6:
        return
    side = outward[::-1] * [-1, 1]
    transform = np.c_[inward, -outward]
    a, b = np.linalg.solve(transform, side * offsets[1] - normal * offsets[0])
    pivot = origin + inward * a + normal * offsets[0]
    tangent = abs(sine) / (1 + forward @ outward)
    for radius in TURN_RADII_M[::-1]:
        trim = radius * tangent
        if not (0 < a + trim <= approach and 0 < b + trim <= departure):
            continue
        turn = fit_service_turn(
            forward, outward, pivot, pivot + (departure - b) * outward, radius
        )
        if turn is not None:
            yield turn


def _turn_overruns_landing(junction, entry, exit, pavement, landings):
    inward, approach = entry
    outward, departure = exit
    forward = -inward
    cross = forward[0] * outward[1] - forward[1] * outward[0]
    if abs(cross) <= CONTACT_TOLERANCE_M:
        return False
    tangent = tan(abs(atan2(cross, forward @ outward)) / 2)
    pivot = np.asarray(junction.coords[0])
    if junction.distance(landings) > TURN_RADII_M[-1] * tangent + CORNER_REACH_M:
        return False
    hits_landing = False
    for radius in TURN_RADII_M:
        trim = radius * tangent
        if trim + REAR_M > approach or trim + FRONT_M >= departure:
            continue
        end = pivot + (trim + CONTACT_TOLERANCE_M) * outward
        if (turn := fit_service_turn(forward, outward, pivot, end, radius)) is None:
            continue
        sweep = turn.envelope()
        if shapely.covers(pavement, sweep).all():
            return False
        overlap = shapely.intersection(sweep, landings)
        hits_landing |= bool(np.any(shapely.area(overlap) > CONTACT_TOLERANCE_M**2))
    return hits_landing


def ground_turns_clear_landings(roads, tags, crossed, pavement, landings):
    """Check modeled turns that can overrun a landing without a paved alternative."""
    axis = roads.geometries[crossed]
    crossed_traffic = _attributes(tags[crossed])
    if "motor" not in crossed_traffic.public_modes:
        return True
    for neighbour in roads.query(axis, "intersects"):
        if neighbour == crossed:
            continue
        street = roads.geometries[neighbour]
        traffic = _attributes(tags[neighbour])
        if "motor" not in traffic.public_modes:
            continue
        for junction in shapely.get_parts(axis.intersection(street)):
            if junction.geom_type != "Point":
                continue
            arms = junction_arms(axis, junction)
            side = junction_arms(street, junction)
            for incoming, incoming_dirs, outgoing, outgoing_dirs in (
                (arms, crossed_traffic.directions, side, traffic.directions),
                (side, traffic.directions, arms, crossed_traffic.directions),
            ):
                for arrival, departure in product(incoming_dirs, outgoing_dirs):
                    entry, exit = incoming.get(-arrival), outgoing.get(departure)
                    if (
                        entry is not None
                        and exit is not None
                        and _turn_overruns_landing(
                            junction, entry, exit, pavement, landings
                        )
                    ):
                        return False
    return True
