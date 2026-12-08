"""Fit a compact-vehicle circuit and its turns from the access ramp."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import route_area

from .horizontal import plan_horizontal_axis
from .parking_decks import AISLE_WIDTH_M
from .service_maneuver import vehicle_sweep

TURN_RADIUS_M = 4.0
TURN_RECIPE = {
    "model": "circle",
    "radius_m": TURN_RADIUS_M,
    "error_m": 0.006,
    "end_guard_m": 0.6,
    "maximum_shift_m": TURN_RADIUS_M,
}


@dataclass(frozen=True, slots=True)
class ParkingCirculation:
    circuit: shapely.LineString
    turns: tuple[shapely.LineString, ...]
    directions: tuple[int, ...]
    swept: shapely.Geometry

    def pavement(self):
        return shapely.union_all(
            [route_area(axis, AISLE_WIDTH_M) for axis in (self.circuit, *self.turns)]
        )


def _intersection(a, u, b, v):
    cross = u[0] * v[1] - u[1] * v[0]
    if abs(cross) < CONTACT_TOLERANCE_M:
        raise ValueError("parallel parking approach")
    delta = b - a
    station = (delta[0] * v[1] - delta[1] * v[0]) / cross
    return a + station * u


def _inset_arm(knots, i, inward, distance):
    fitted = knots.copy()
    count = len(knots)
    a, b = knots[i], knots[(i + 1) % count]
    before, after = knots[i - 1], knots[(i + 2) % count]
    edge = b - a
    shifted = a + distance * inward
    fitted[i] = _intersection(shifted, edge, before, a - before)
    fitted[(i + 1) % count] = _intersection(shifted, edge, b, after - b)
    if (fitted[(i + 1) % count] - fitted[i]) @ edge <= 0:
        raise ValueError("parking inset reverses the aisle")
    return fitted


def _round_circuit(knots, i):
    j = (i + 1) % len(knots)
    a, b = knots[i], knots[j]
    middle = (a + b) * 0.5
    split = (b - a) / np.linalg.norm(b - a) * 0.02
    chain = np.vstack([middle + split, np.roll(knots, -j, axis=0), middle - split])
    curve, _ = plan_horizontal_axis(chain, TURN_RECIPE)
    circuit = shapely.LineString(np.vstack([curve, curve[0]]))
    if not circuit.is_ring:
        raise ValueError("parking circuit crosses itself")
    return circuit


def _turns(circuit, a, b, approach):
    heel, mouth = np.asarray(approach.coords)[-2:]
    run = np.linalg.norm(mouth - heel)
    forward = (mouth - heel) / run
    start = mouth - min(run, 2 * TURN_RADIUS_M) * forward
    edge = b - a
    edge /= np.linalg.norm(edge)
    pivot = _intersection(mouth, forward, a, edge)
    if (pivot - mouth) @ forward <= 0:
        raise ValueError("parking junction is outside the ramp mouth")
    turns = []
    for sign, end in ((-1, a), (1, b)):
        run = (end - pivot) @ edge * sign
        stop = pivot + min(run - CONTACT_TOLERANCE_M, 2 * TURN_RADIUS_M) * sign * edge
        chord = shapely.LineString([stop - 0.15 * sign * edge, stop])
        if not circuit.buffer(CONTACT_TOLERANCE_M).covers(chord):
            raise ValueError("parking turn has no straight aisle contact")
        curve, _ = plan_horizontal_axis([start, pivot, stop], TURN_RECIPE)
        turns.append(shapely.LineString(curve))
    return tuple(turns)


def fit_parking_circulation(aisle, approach, deck, ramp, directions):
    if not directions:
        return None
    knots = np.asarray(aisle.coords)[:-1]
    ends = np.roll(knots, -1, axis=0)
    segments = shapely.linestrings(np.stack([knots, ends], axis=1))
    i = int(np.argmin(shapely.distance(segments, shapely.Point(approach.coords[-1]))))
    j = (i + 1) % len(knots)
    inward = (ends[i] - knots[i])[::-1] * [-1, 1]
    inward *= (1 if shapely.is_ccw(aisle) else -1) / np.linalg.norm(inward)
    available = deck.union(ramp).buffer(CONTACT_TOLERANCE_M)
    deck_limit = deck.buffer(CONTACT_TOLERANCE_M)
    shapely.prepare(available)
    shapely.prepare(deck_limit)
    for step in range(9):
        try:
            fitted = _inset_arm(knots, i, inward, step * TURN_RADIUS_M / 8)
            circuit = _round_circuit(fitted, i)
            turns = _turns(circuit, fitted[i], fitted[j], approach)
        except ValueError:
            continue
        circuit_sweep = vehicle_sweep(circuit, directions, TURN_RADIUS_M)
        if not shapely.covers(deck_limit, circuit_sweep).all():
            continue
        turn_sweeps = [
            vehicle_sweep(
                turn, tuple(sign * entry for sign in directions), TURN_RADIUS_M
            )
            for turn, entry in zip(turns, (-1, 1), strict=True)
        ]
        if all(shapely.covers(available, sweep).all() for sweep in turn_sweeps):
            return ParkingCirculation(
                circuit,
                turns,
                directions,
                shapely.union_all(np.concatenate([circuit_sweep, *turn_sweeps])),
            )
    return None
