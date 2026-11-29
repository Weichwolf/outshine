"""Trace mapped ground approaches to elevated road portals."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely
from shapely.ops import substring

from .route_graph import ROADS
from .route_tiles import geography

DESIGN_TIE_IN_M = 65.0


@dataclass(frozen=True)
class BridgeApproach:
    points: np.ndarray
    entry: bool
    exit: bool


@dataclass(frozen=True, slots=True)
class MappedBridgeRamp:
    points: np.ndarray
    layer: int
    ground: BridgeApproach
    entry: bool
    exit: bool


def _tie_in(approach, width):
    points = np.asarray(approach.coords)
    stations = np.r_[0.0, np.linalg.norm(np.diff(points, axis=0), axis=1).cumsum()]
    start = np.maximum(4.0, stations[:-1] + 0.75 * width)
    stop = np.minimum(stations[-1] - 4, stations[1:])
    stop = np.minimum(stop, DESIGN_TIE_IN_M + width)
    valid = stop > start + 1e-3
    if not valid.any():
        return None
    choice = np.clip(DESIGN_TIE_IN_M, start[valid], stop[valid] - 1e-3)
    return substring(
        approach, 0, float(choice[np.argmin(abs(choice - DESIGN_TIE_IN_M))])
    )


def extend_carriageway(line, width, approaches):
    anchors, mouths, extensions = [], [], []
    coords = np.asarray(line.coords)
    for end, approach in enumerate(approaches):
        if approach is None:
            continue
        tied = _tie_in(shapely.LineString(approach.points), width)
        if tied is None:
            return None
        route = np.asarray(tied.coords)
        direction = route[-1] - route[-2]
        side = direction[::-1] * [1, -1] / np.linalg.norm(direction)
        anchors.append(
            shapely.LineString(route[-1] + np.outer([-width / 2, width / 2], side))
        )
        mouths.append(shapely.Point(route[0]))
        extensions.append(tied)
        coords = (
            np.vstack((coords, route[1:])) if end else np.vstack((route[:0:-1], coords))
        )
    return shapely.LineString(coords), anchors, mouths, extensions


def _motor_spokes(paths, on_domain):
    outward = defaultdict(dict)
    for path in paths:
        tags = path.attributes
        if tags.kind not in ROADS or not on_domain(tags.domain):
            continue
        for a, b in pairwise(path.nodes):
            for terminal, peer, direction in ((a, b, 1), (b, a, -1)):
                modes = outward[terminal].setdefault(peer, set())
                if "motor" in tags.modes_in(direction):
                    modes.add(1)
                if "motor" in tags.modes_in(-direction):
                    modes.add(-1)
    return outward


def mapped_approaches(graph, project):
    outward = _motor_spokes(
        graph.paths, lambda domain: domain == ("land", 0, "", "", False)
    )
    result = {}
    for portal in graph.portals:
        _, layer, role, _, _ = portal.structure.domain
        enter = "motor" in portal.enter_modes
        exit = "motor" in portal.exit_modes
        if role != "bridge" or layer <= 0 or not (enter or exit):
            continue
        required = ({-1} if enter else set()) | ({1} if exit else set())
        ground = portal.ground
        points = [ground]
        next_point = portal.ground_next
        explored = {ground}
        while len(points) <= 64:
            choices = [
                peer
                for peer, modes in outward[ground].items()
                if peer not in explored
                and required.issubset(modes)
                and (next_point is None or peer.point == next_point)
            ]
            if len(choices) != 1 or choices[0].cut is not None:
                break
            ground = choices[0]
            points.append(ground)
            explored.add(ground)
            next_point = None
        if len(points) >= 2:
            xy = project(*np.asarray([geography(p.point) for p in points]).T)
            result[layer, tuple(np.round(xy[0], 6))] = BridgeApproach(xy, enter, exit)
    return result


def mapped_bridge_ramps(graph, project, ground_approaches):
    if not graph.bridge_joints:
        return {}
    outward = _motor_spokes(graph.paths, lambda domain: domain[2] == "bridge")
    result = {}
    for joint in graph.bridge_joints:
        required = ({-1} if joint.to_upper else set()) | (
            {1} if joint.to_lower else set()
        )
        points = [joint.lower]
        seen = {joint.lower}
        current = joint.lower
        next_point = joint.lower_next
        while len(points) <= 64:
            choices = [
                peer
                for peer, moves in outward[current].items()
                if peer not in seen
                and peer.cut is None
                and required.issubset(moves)
                and (next_point is None or peer.point == next_point)
            ]
            if len(points) > 1 and not choices:
                xy = project(*np.asarray([geography(n.point) for n in points]).T)
                below = current.domain[1]
                land = ground_approaches.get((below, tuple(np.round(xy[-1], 6))))
                if (
                    land is not None
                    and (not joint.to_upper or land.entry)
                    and (not joint.to_lower or land.exit)
                ):
                    key = joint.upper.domain[1], tuple(np.round(xy[0], 6))
                    result[key] = MappedBridgeRamp(
                        xy, below, land, joint.to_upper, joint.to_lower
                    )
                break
            if len(choices) != 1:
                break
            current = choices[0]
            points.append(current)
            seen.add(current)
            next_point = None
    return result
