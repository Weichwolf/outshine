"""Fit perpendicular parking bays that can be used while neighbours are occupied."""

from dataclasses import dataclass
from functools import cache
from math import ceil

import numpy as np
import shapely
from shapely.affinity import affine_transform

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .parking_decks import (
    AISLE_WIDTH_M,
    BAY_DEPTH_M,
    BAY_LINE_HALF_WIDTH_M,
    BAY_WIDTH_M,
)
from .service_maneuver import (
    FIRST_TURN_RADIUS_M,
    VEHICLE_LENGTH_OFFSETS_M,
    fit_service_turn,
)
from .tunnel_lighting import ceiling_luminaires

NOSE_MARGIN_M = 0.20
VEHICLE_MARGIN_M = 0.025
LAYOUT_STEP_M = 0.05
PEDESTRIAN_MARGIN_M = 0.35
BAY_PAINT_OFFSET_M = 0.0005


@dataclass(frozen=True, slots=True)
class ParkingBay:
    footprint: shapely.Polygon
    occupied: shapely.Polygon
    maneuver: shapely.Geometry
    aisle_direction: int

    def marking(self):
        corners = np.asarray(self.footprint.exterior.coords)
        return shapely.LineString(corners[1:]).buffer(
            BAY_LINE_HALF_WIDTH_M, cap_style="flat", join_style="mitre"
        )


@dataclass(frozen=True, slots=True)
class BayTemplate:
    footprint: shapely.Polygon
    occupied: shapely.Polygon
    maneuver: shapely.Geometry
    pitch: float
    end_margin: float

    def place(self, origin, forward, inward, direction):
        travel = direction * forward
        transform = (*np.column_stack([travel, inward]).ravel(), *origin)
        return ParkingBay(
            affine_transform(self.footprint, transform),
            affine_transform(self.occupied, transform),
            affine_transform(self.maneuver, transform),
            direction,
        )


@cache
def _bay_template():
    mouth = AISLE_WIDTH_M / 2
    back = mouth + BAY_DEPTH_M
    parked = back - VEHICLE_LENGTH_OFFSETS_M.max() - NOSE_MARGIN_M
    turn = fit_service_turn(
        np.array([1.0, 0.0]),
        np.array([0.0, 1.0]),
        np.zeros(2),
        np.array([0.0, parked]),
        FIRST_TURN_RADIUS_M,
    )
    occupied = shapely.Polygon(turn.corners()[-1])
    maneuver = shapely.union_all(turn.envelope())
    _, rear, half_width, front = occupied.bounds
    left, _, right, _ = maneuver.bounds
    adjacent = maneuver.intersection(
        shapely.box(left, rear - VEHICLE_MARGIN_M, right, front + VEHICLE_MARGIN_M)
    )
    pitch = max(abs(adjacent.bounds[0]), abs(adjacent.bounds[2])) + half_width
    pitch = max(
        BAY_WIDTH_M, ceil((pitch + VEHICLE_MARGIN_M) / LAYOUT_STEP_M) * LAYOUT_STEP_M
    )
    half = pitch / 2
    footprint = shapely.Polygon(
        [(-half, mouth), (half, mouth), (half, back), (-half, back)]
    )
    return BayTemplate(footprint, occupied, maneuver, pitch, max(-left, right))


def _straight_runs(circuit):
    points = np.asarray(circuit.coords)[:-1]
    following = np.roll(points, -1, axis=0) - points
    lengths = np.linalg.norm(following, axis=1)
    tangents = following / lengths[:, None]
    previous = np.roll(tangents, 1, axis=0)
    changes = np.linalg.norm(tangents - previous, axis=1) > 1e-6
    turns = points[changes]
    return zip(turns, np.roll(turns, -1, axis=0), strict=True)


def fit_parking_bays(circulation, deck, gallery):
    template = _bay_template()
    pedestrian = gallery.buffer(PEDESTRIAN_MARGIN_M)
    drive_space = deck.difference(pedestrian)
    reserved = circulation.swept.union(pedestrian)
    shapely.prepare(drive_space)
    shapely.prepare(reserved)
    slots = []
    for a, b in _straight_runs(circulation.circuit):
        length = np.linalg.norm(b - a)
        count = int((length - 2 * template.end_margin) // template.pitch)
        if count <= 0:
            continue
        forward = (b - a) / length
        normal = forward[::-1] * [-1, 1]
        for side in (-1, 1):
            for slot in range(count):
                station = (
                    length - (count - 1) * template.pitch
                ) / 2 + slot * template.pitch
                origin = a + station * forward
                candidates = []
                for direction in circulation.directions:
                    bay = template.place(origin, forward, side * normal, direction)
                    if (
                        drive_space.covers(bay.footprint)
                        and not reserved.intersects(bay.footprint)
                        and drive_space.covers(bay.maneuver)
                    ):
                        candidates.append(bay)
                if candidates:
                    slots.append(candidates)
    neighbours = shapely.STRtree(
        [slot[0].occupied.buffer(VEHICLE_MARGIN_M) for slot in slots]
    )
    footprints = shapely.STRtree([slot[0].footprint for slot in slots])
    maneuvers = shapely.STRtree([bay.maneuver for slot in slots for bay in slot])
    chosen_slots = np.zeros(len(slots), dtype=bool)
    chosen_turns = np.zeros(len(maneuvers.geometries), dtype=bool)
    accepted = []
    offset = 0
    for index, slot in enumerate(slots):
        shared = footprints.query(
            slot[0].footprint.buffer(-CONTACT_TOLERANCE_M), "intersects"
        )
        if not chosen_slots[shared].any():
            for option, bay in enumerate(slot):
                blocked = neighbours.query(bay.maneuver, "intersects")
                obstructed = maneuvers.query(
                    bay.occupied.buffer(VEHICLE_MARGIN_M), "intersects"
                )
                if not (chosen_slots[blocked].any() or chosen_turns[obstructed].any()):
                    chosen_slots[index] = True
                    chosen_turns[offset + option] = True
                    accepted.append(bay)
                    break
        offset += len(slot)
    return tuple(accepted)


def parking_bay_luminaires(bays, ceiling):
    fixtures = []
    spacing = 2 * _bay_template().pitch - LAYOUT_STEP_M
    for bay in bays:
        center = np.asarray(bay.footprint.centroid.coords[0])
        if any(
            np.linalg.norm(center - lamp.position[:2]) < spacing for lamp in fixtures
        ):
            continue
        a, b = np.asarray(bay.footprint.exterior.coords)[:2]
        seat = shapely.LineString([center - (b - a) / 4, center + (b - a) / 4])
        fixtures.extend(ceiling_luminaires(seat, ceiling))
    return tuple(fixtures)
