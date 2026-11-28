"""Form the fixed and switched running paths of grounded tram junctions."""

from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from .horizontal import corner

PREFERRED_TURN_RADIUS_M = 20.0
MINIMUM_TURN_RADIUS_M = 12.0
TURN_CHORD_ERROR_M = 0.002


@dataclass(frozen=True, slots=True)
class TramTurnout:
    members: tuple
    main: shapely.LineString
    branch: shapely.LineString

    def flangeways(self, separation, *, branch_selected=False):
        active, inactive = (
            (self.branch, self.main) if branch_selected else (self.main, self.branch)
        )
        start = shapely.Point(inactive.coords[0])
        shared = shapely.get_parts(inactive.intersection(active.buffer(separation)))
        prefix = max(
            (part.length for part in shared if part.distance(start) < 1e-7),
            default=0.0,
        )
        if prefix >= inactive.length:
            return (active,)
        return active, substring(inactive, prefix, inactive.length)


@dataclass(frozen=True, slots=True)
class TramFormation:
    ordinary: tuple
    turnouts: tuple

    @property
    def axes(self):
        return (
            *self.ordinary,
            *(
                axis
                for switch in self.turnouts
                for axis in (switch.main, switch.branch)
            ),
        )

    def flangeways(self, separation):
        return (
            *self.ordinary,
            *(
                axis
                for switch in self.turnouts
                for axis in switch.flangeways(separation)
            ),
        )


def _joined_axis(stem, exit, allowance):
    knots = np.concatenate((stem[::-1], exit[1:]))
    pivot = len(stem) - 1
    chords = np.diff(knots[pivot - 1 : pivot + 2], axis=0)
    spans = np.linalg.norm(chords, axis=1)
    heading = np.arctan2(chords[:, 1], chords[:, 0])
    angle = (heading[1] - heading[0] + np.pi) % (2 * np.pi) - np.pi
    if abs(angle) < 1e-5:
        line = shapely.LineString(knots)
        return (line, None) if line.is_simple else None
    cut_per_radius = np.tan(abs(angle) / 2)
    shift_per_radius = 1 / np.cos(angle / 2) - 1
    radius = min(
        PREFERRED_TURN_RADIUS_M,
        (spans.min() - TURN_CHORD_ERROR_M) / cut_per_radius,
        allowance / shift_per_radius,
    )
    if radius < MINIMUM_TURN_RADIUS_M:
        return None
    turn, _ = corner(
        knots,
        pivot,
        angle,
        heading[0],
        radius * cut_per_radius,
        {"model": "circle", "radius_m": radius, "error_m": TURN_CHORD_ERROR_M},
    )
    line = shapely.LineString(np.vstack((knots[:pivot], turn, knots[pivot + 1 :])))
    return (line, shapely.LineString(turn)) if line.is_simple else None


def _turnout(arms, allowance, tracks):
    indices, outward = zip(*arms, strict=True)
    tangents = np.asarray([xy[1] - xy[0] for xy in outward])
    lengths = np.linalg.norm(tangents, axis=1)
    if np.any(lengths < 1e-6):
        return None
    tangents /= lengths[:, None]
    aligned = tangents @ tangents.T
    np.fill_diagonal(aligned, -1.0)
    stem = np.flatnonzero((aligned < 0).all(axis=1))
    if len(stem) != 1:
        return None
    stem = int(stem[0])
    exits = sorted(
        (i for i in range(3) if i != stem), key=lambda i: (aligned[stem, i], indices[i])
    )
    paths = []
    for index in exits:
        choice = _joined_axis(outward[stem], outward[index], allowance)
        if choice is None:
            return None
        path, arc = choice
        if arc is not None and any(
            other not in indices
            for other in tracks.query(arc, "dwithin", 2 * allowance)
        ):
            return None
        paths.append(path)
    return TramTurnout(indices, *paths)


def tram_formation(courses, allowance):
    ends = defaultdict(list)
    for index, (nodes, line) in enumerate(courses):
        xy = np.asarray(line.coords)
        for endpoint, pointing_out in ((nodes[0], xy), (nodes[-1], xy[::-1])):
            if endpoint.cut is None:
                ends[endpoint].append((index, pointing_out))
    candidates = [arms for arms in ends.values() if len(arms) == 3]
    if not candidates:
        return TramFormation(tuple(line for _, line in courses), ())
    incidence = Counter(index for arms in candidates for index, _ in arms)
    tracks = shapely.STRtree([line for _, line in courses])
    turnouts = tuple(
        turn
        for arms in candidates
        if all(incidence[index] == 1 for index, _ in arms)
        and (turn := _turnout(arms, allowance, tracks)) is not None
    )
    replaced = {index for turn in turnouts for index in turn.members}
    ordinary = tuple(
        line for index, (_, line) in enumerate(courses) if index not in replaced
    )
    return TramFormation(ordinary, turnouts)
