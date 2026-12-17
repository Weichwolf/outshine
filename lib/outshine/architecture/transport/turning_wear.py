"""Repeated tyre paths on the paved part of an at-grade junction."""

from itertools import product

import numpy as np
import shapely

from .ground_turn_clearance import junction_arms, lane_turns


def _tracks(origin, entry, exit, offsets, pavement):
    for turn in lane_turns(origin, entry, exit, offsets):
        tracks = shapely.linestrings(turn.wheels()[:-1, 0].transpose(1, 0, 2))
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
