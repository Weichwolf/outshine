"""Repeated tyre paths on the paved part of an at-grade junction."""

from itertools import product

import numpy as np
import shapely

from .ground_turn_clearance import TURN_RADII_M, junction_arms
from .service_maneuver import fit_service_turn


def _tracks(origin, entry, exit, offsets, pavement):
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
        if turn is None:
            continue
        axle = turn.centres[:-1]
        normals = turn.directions[:-1, ::-1] * [-1, 1]
        tracks = shapely.linestrings(
            axle + np.array([-0.78, 0.78])[:, None, None] * normals
        )
        if shapely.covers(pavement, tracks).all():
            yield from tracks
            return


def turning_tracks(courses, junctions, pairs):
    for point, (i, j) in zip(junctions, pairs):
        roads = courses[i], courses[j]
        pavement = roads[0].footprint.union(roads[1].footprint)
        arms = [junction_arms(road.axis, point) for road in roads]
        # Inner lanes meet near the centre even on wide carriageways.
        offsets = np.array(
            [
                road.width / (2 * road.lanes) if road.lanes % 2 == 0 else 0
                for road in roads
            ]
        )
        for (a, entry), (b, exit) in product(*[arm.items() for arm in arms]):
            if not any(
                -a * sign in roads[0].directions and b * sign in roads[1].directions
                for sign in (1, -1)
            ):
                continue
            for sign in (1, -1) if offsets.any() else (1,):
                yield from _tracks(
                    np.asarray(point.coords[0]), entry, exit, sign * offsets, pavement
                )
