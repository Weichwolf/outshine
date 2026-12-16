"""Fit one circular rise inside a surveyed annular building wing.

This checks a compact vehicle on the winding section only. Straight approaches,
supports and connections to other floors remain separate checks.
"""

from dataclasses import dataclass
from math import ceil, cos, pi, sin, sqrt

import numpy as np
import shapely
from outshine.architecture.transport.parking_decks import AISLE_WIDTH_M
from outshine.architecture.transport.service_maneuver import (
    ARC_STEP_RAD,
    FIRST_TURN_RADIUS_M,
    SWEEP_MARGIN_M,
    VEHICLE_LENGTH_OFFSETS_M,
    VEHICLE_WIDTH_OFFSETS_M,
    WHEELBASE_M,
)
from shapely.ops import substring


@dataclass(frozen=True)
class Helix:
    deck: np.ndarray
    rear_axle: np.ndarray
    inner_grade: float


def fit_helix(building, courtyard, crossing, *, rise, grade, margin, clockwise):
    """Fit a complete turn around an interior ring in projected metres."""
    if not (rise > 0 and grade > 0 and margin >= 0):
        raise ValueError("positive rise and grade and nonnegative wall margin required")
    count = ceil(2 * pi / ARC_STEP_RAD)
    step = 2 * pi / count
    chord = cos(step / 2)
    hole = building.interiors[courtyard]
    centre = shapely.Polygon(hole).centroid
    if not shapely.Polygon(hole).contains(centre):
        return None
    origin = np.asarray(centre.coords[0])
    ray = np.asarray(crossing.coords[0]) - origin
    preferred = np.linalg.norm(ray)
    inner_wall = np.linalg.norm(shapely.get_coordinates(hole) - origin, axis=1).max()
    outer_wall = min(
        ring.distance(centre)
        for i, ring in enumerate([building.exterior, *building.interiors], start=-1)
        if i != courtyard
    )
    if not inner_wall < preferred < outer_wall:
        return None

    # The inner chord must clear the courtyard. Each sloping triangle is
    # horizontal on one radial edge, so its run is r sin(step), not arc length.
    width = AISLE_WIDTH_M
    lower = max((inner_wall + margin) / chord, rise / (count * grade * sin(step)))
    upper = outer_wall - margin - width
    if lower > upper:
        return None
    # Keep half a wheelbase level at each landing. Ease the grade over
    # two wheelbases, then normalize the increments to the required rise.
    run = lower * sin(step)
    flat = ceil(0.5 * WHEELBASE_M / run)
    ease = ceil(2 * WHEELBASE_M / run)
    index = np.arange(count)
    blend = np.clip((np.minimum(index, index[::-1]) - flat + 1) / ease, 0, 1)
    weight = blend * blend * (3 - 2 * blend)
    if not weight.any():
        return None
    increments = rise * weight / weight.sum()
    lower = max(lower, increments.max() / (grade * sin(step)))
    if lower > upper:
        return None
    inner = np.clip(preferred - width / 2, lower, upper)
    outer = inner + width
    half = abs(VEHICLE_WIDTH_OFFSETS_M).max()
    reach = abs(VEHICLE_LENGTH_OFFSETS_M).max()
    available = outer * chord - SWEEP_MARGIN_M
    if available <= reach:
        return None
    minimum = max(FIRST_TURN_RADIUS_M, inner + half + SWEEP_MARGIN_M)
    maximum = sqrt(available**2 - reach**2) - half
    if minimum > maximum:
        return None
    axle = np.clip(preferred, minimum, maximum)
    angle = np.linspace(0, -2 * pi if clockwise else 2 * pi, count + 1)
    angle += np.arctan2(ray[1], ray[0])
    radial = np.column_stack((np.cos(angle), np.sin(angle)))
    radial[-1] = radial[0]
    section = np.stack([origin + radial * r for r in (inner, outer, axle)], axis=1)
    heights = np.r_[0, increments.cumsum()][:, None, None]
    xyz = np.concatenate(
        (section, np.broadcast_to(heights, (*section.shape[:2], 1))), axis=2
    )
    return Helix(xyz[:, :2], xyz[:, 2], increments.max() / (inner * sin(step)))


def winding_routes(transport):
    """Find unambiguous one-way runs from a lower portal to its overpass."""
    roads = {}
    outgoing = {}
    for geom, tags in transport:
        if tags.get("class") != "service":
            continue
        direction = tags.get("oneway")
        for line in shapely.get_parts(geom):
            if line.geom_type != "LineString" or line.is_empty:
                continue
            if direction in (-1, "-1", "reverse"):
                line = line.reverse()
            elif direction not in (1, "1", "yes", "true"):
                for point in (line.coords[0], line.coords[-1]):
                    outgoing.setdefault(point, set()).add(None)
                continue
            roads[line] = tags.get("brunnel")
            outgoing.setdefault(line.coords[0], set()).add(line)
    for portal, role in roads.items():
        if role != "tunnel":
            continue
        chain = [portal]
        seen = {portal}
        while len(candidates := outgoing.get(chain[-1].coords[-1], ())) == 1:
            line = next(iter(candidates))
            if line is None or line in seen:
                break
            if roads[line] == "bridge" and line.crosses(portal):
                crossing = line.intersection(portal)
                if crossing.geom_type == "Point":
                    turn = shapely.LineString(
                        [
                            crossing.coords[0],
                            *substring(
                                portal, portal.project(crossing), portal.length
                            ).coords[1:],
                            *(point for leg in chain[1:] for point in leg.coords[1:]),
                            *substring(line, 0, line.project(crossing)).coords[1:-1],
                            crossing.coords[0],
                        ]
                    )
                    if turn.is_ring:
                        yield turn
                break
            seen.add(line)
            chain.append(line)


def fit_winding_route(building, route, *, rise, grade, margin):
    """Use the crossing as the seam and the enclosed void as the axis."""
    if not route.is_ring or not building.covers(route):
        return None
    loop = shapely.Polygon(route)
    holes = [i for i, ring in enumerate(building.interiors) if loop.contains(ring)]
    if len(holes) != 1:
        return None
    return fit_helix(
        building,
        holes[0],
        shapely.Point(route.coords[0]),
        rise=rise,
        grade=grade,
        margin=margin,
        clockwise=not shapely.is_ccw(route),
    )
