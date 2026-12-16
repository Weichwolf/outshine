"""Recover a compressed passing loop without moving the station junctions."""

from collections import defaultdict
from dataclasses import dataclass, replace

import numpy as np
import shapely

from .rail_design import DEFAULT_RAIL_DESIGN
from .rail_parameters import BALLAST_WIDTH
from .rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    TURN_CHORD_ERROR_M,
    TrackLayout,
    course_ends,
    round_exit_bends,
    track_layout,
)
from .rail_vehicle import CAR_LENGTH_M, passenger_path_clear
from .route_records import RouteNode


@dataclass(frozen=True)
class StationLoop:
    node: RouteNode
    courses: tuple
    routes: tuple
    layout: TrackLayout
    required: tuple

    def supported_by(self, products):
        axes = [
            axis
            for bed, _ in products
            for axis in (
                bed.layout.axes if bed.layout else (shapely.LineString(bed.centreline),)
            )
        ]
        corridor = shapely.union_all(
            shapely.buffer(axes, ALIGNMENT_ALLOWANCE_M + TURN_CHORD_ERROR_M)
        )
        return all(corridor.covers(part) for part in self.required)


def _spread(courses, arms, stock, fork, extent):
    origin, end = stock[:2]
    tangent = end - origin
    run = np.linalg.norm(tangent)
    if len(fork) < 3 or run <= 2 * CAR_LENGTH_M:
        return
    tangent /= run
    normal = tangent[::-1] * [-1, 1]
    lead = fork[1] - origin
    offset = lead @ normal
    if not 0 < abs(offset) < BALLAST_WIDTH or lead @ tangent <= 0:
        return
    normal *= np.sign(offset)
    reach = BALLAST_WIDTH * (lead @ tangent) / abs(offset)
    if (
        reach < CAR_LENGTH_M
        or reach >= run
        or not extent.covers(shapely.Point(origin + reach * tangent))
    ):
        return
    # Continue the diverging tangent until the two ballast strips separate.
    fork = fork.copy()
    fork[1] = origin + reach * tangent + BALLAST_WIDTH * normal
    for i in range(2, len(fork) - 1):
        if (fork[i] - origin) @ tangent <= reach:
            return
        fork[i] += max(0, BALLAST_WIDTH - (fork[i] - origin) @ normal) * normal
    changed = {arms[1]: fork}
    parallels = []
    for i, (_, line) in enumerate(courses):
        if i in arms:
            continue
        xy = np.asarray(line.coords)
        x = (xy - origin) @ tangent
        if x[-1] < x[0]:
            xy, x = xy[::-1], x[::-1]
        if x[0] >= 0 or x[-1] <= reach or np.any(np.diff(x) <= 0):
            continue
        y = (xy - origin) @ normal
        distance = np.interp(reach, x, y)
        if distance > 0:
            parallels.append((distance, i, xy, x, y))
    clearance = 2 * BALLAST_WIDTH
    for distance, i, xy, x, y in sorted(parallels):
        if distance >= clearance:
            break
        j = np.searchsorted(x, 0)
        if j == len(x) - 1 or y[j] <= 0 or abs(y[j] - distance) > BALLAST_WIDTH:
            return
        shift = np.maximum(0, clearance - y)
        shift[:j] = shift[j] * np.clip(
            (x[:j] + 2 * CAR_LENGTH_M) / (x[j] + 2 * CAR_LENGTH_M), 0, 1
        )
        shift[-1] = 0
        if shift[0] or shift.max() > BALLAST_WIDTH + ALIGNMENT_ALLOWANCE_M:
            return
        changed[i] = xy + shift[:, None] * normal
        clearance += BALLAST_WIDTH
    return changed


def station_loops(courses, routes, extent, platforms, design_for, fitted):
    groups = defaultdict(list)
    for i, (nodes, _) in enumerate(courses):
        groups[frozenset((nodes[0], nodes[-1]))].append(i)
    ends = course_ends(courses)
    for pair in groups.values():
        if len(pair) != 2:
            continue
        nodes = courses[pair[0]][0]
        for node in (nodes[0], nodes[-1]):
            members = tuple(i for i, _ in ends[node])
            if len(members) != 3 or frozenset(members) in fitted:
                continue
            if not set(pair) < set(members):
                continue
            (stem,) = set(members) - set(pair)

            def outward(i, node=node):
                nodes, line = courses[i]
                xy = np.asarray(line.coords)
                return xy if nodes[0] == node else xy[::-1]

            a = outward(pair[0])
            if (
                not extent.covers(shapely.Point(a[0]))
                or extent.covers(shapely.Point(a[-1]))
                or extent.covers(shapely.Point(outward(stem)[-1]))
            ):
                continue
            stock, branch = sorted(
                pair, key=lambda i: -np.linalg.norm(np.diff(outward(i)[:2], axis=0))
            )
            arms = stock, branch, stem
            changed = {}
            for i, xy in (
                _spread(courses, arms, outward(stock), outward(branch), extent) or {}
            ).items():
                line = courses[i][1]
                if not np.array_equal(line.coords[0], xy[0]):
                    xy = xy[::-1]
                changed[i] = shapely.LineString(xy)
            if (
                not changed
                or any(not line.is_simple for line in changed.values())
                or any(
                    design_for(courses[i][1]) != DEFAULT_RAIL_DESIGN
                    for i in set(arms) | changed.keys()
                )
            ):
                continue
            revised = tuple(
                (nodes, changed.get(i, axis)) for i, (nodes, axis) in enumerate(courses)
            )
            mapping = {courses[i][1]: line for i, line in changed.items()}
            if not mapping.keys() <= set(routes):
                continue
            local = track_layout(tuple(revised[i] for i in arms), ALIGNMENT_ALLOWANCE_M)
            if len(local.turnouts) != 1:
                continue
            switch = local.turnouts[0]
            bend = shapely.Point(
                changed[branch].coords[1 if courses[branch][0][0] == node else -2]
            ).buffer(BALLAST_WIDTH)
            turn = replace(
                switch,
                members=members,
                main=round_exit_bends(switch.main, BALLAST_WIDTH, region=bend),
                branch=round_exit_bends(switch.branch, BALLAST_WIDTH, region=bend),
            )
            inside = extent.buffer(-BALLAST_WIDTH / 2)
            required = tuple(
                revised[i][1].intersection(inside) for i in set(arms) | changed.keys()
            )
            if not all(
                part.geom_type == "LineString" and passenger_path_clear(part, platforms)
                for part in required
            ):
                continue
            yield StationLoop(
                node,
                revised,
                tuple(mapping.get(axis, axis) for axis in routes),
                TrackLayout((), (turn,)),
                required,
            )
