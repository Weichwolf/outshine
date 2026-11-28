"""Trace mapped ground approaches to elevated road portals."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

import numpy as np

from .route_graph import ROADS
from .route_tiles import geography


@dataclass(frozen=True)
class BridgeApproach:
    points: np.ndarray
    entry: bool
    exit: bool


def mapped_approaches(graph, project):
    outward = defaultdict(dict)
    for path in graph.paths:
        tags = path.attributes
        if tags.kind not in ROADS or tags.domain != ("land", 0, "", "", False):
            continue
        for a, b in pairwise(path.nodes):
            for terminal, peer, direction in ((a, b, 1), (b, a, -1)):
                modes = outward[terminal].setdefault(peer, set())
                if "motor" in tags.modes_in(direction):
                    modes.add(1)
                if "motor" in tags.modes_in(-direction):
                    modes.add(-1)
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
