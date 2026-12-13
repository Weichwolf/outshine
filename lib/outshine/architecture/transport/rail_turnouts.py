"""Form the fixed and switched running paths at mapped rail junctions."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import chain

import numpy as np
import shapely
from shapely.ops import substring

from .horizontal import corner, tangent_arcs
from .rail_parameters import BALLAST_WIDTH

ALIGNMENT_ALLOWANCE_M = 0.20
PREFERRED_TURN_RADIUS_M = 20.0
MINIMUM_TURN_RADIUS_M = 12.0
TURN_CHORD_ERROR_M = 0.002
STEM_TOLERANCE_M = 2e-5


def common_switch_stem(main, branch):
    start = shapely.Point(main.coords[0])
    if not shapely.dwithin(start, shapely.Point(branch.coords[0]), STEM_TOLERANCE_M):
        return 0.0
    overlap = main.intersection(branch.buffer(STEM_TOLERANCE_M))
    return max(
        (
            part.length
            for part in shapely.get_parts(overlap)
            if shapely.dwithin(part, start, STEM_TOLERANCE_M)
        ),
        default=0.0,
    )


def minimum_switch_stem(recipe):
    return 2 * recipe.sleeper_spacing_m + recipe.sleeper_width_m


@dataclass(frozen=True, slots=True)
class Turnout:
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
class RailDiamond:
    members: frozenset[int]
    axes: tuple[shapely.LineString, shapely.LineString]


@dataclass(frozen=True, slots=True)
class TrackLayout:
    ordinary: tuple
    turnouts: tuple
    diamonds: tuple[RailDiamond, ...] = ()

    @property
    def fixed_axes(self):
        return (
            *self.ordinary,
            *(axis for diamond in self.diamonds for axis in diamond.axes),
        )

    @property
    def axes(self):
        return (
            *self.fixed_axes,
            *(
                axis
                for switch in self.turnouts
                for axis in (switch.main, switch.branch)
            ),
        )

    def running_axes(self, positions):
        return (
            *self.fixed_axes,
            *(
                turn.branch if branch else turn.main
                for turn, branch in zip(self.turnouts, positions, strict=True)
            ),
        )

    def flangeways(self, separation, positions=None):
        if positions is None:
            positions = (False,) * len(self.turnouts)
        return (
            *self.fixed_axes,
            *(
                axis
                for switch, branch in zip(self.turnouts, positions, strict=True)
                for axis in switch.flangeways(separation, branch_selected=branch)
            ),
        )


def crossover_pairs(turnouts):
    tips = defaultdict(list)
    for turn in turnouts:
        tips[turn.branch.coords[-1]].append(turn)
    for pair in tips.values():
        if len(pair) == 2:
            common = set(pair[0].members).intersection(pair[1].members)
            if len(common) == 1:
                yield pair, common.pop()


def join_track_axes(stem, exit, allowance, *, crossover=False):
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
    if crossover:
        available = spans.min() - BALLAST_WIDTH
        radius = max(
            radius, min(available / cut_per_radius, allowance / shift_per_radius)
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


def round_exit_bends(axis, guard, *, region=None):
    xy = np.asarray(axis.coords)
    locked = np.ones(len(xy), dtype=bool)
    spans = np.linalg.norm(np.diff(xy, axis=0), axis=1)
    locked[1:-1] = np.minimum(spans[:-1], spans[1:]) <= guard
    if region is not None:
        locked[1:-1] |= ~shapely.intersects_xy(region, *xy[1:-1].T)
    if locked.all():
        return axis
    arcs = dict(
        tangent_arcs(
            xy,
            locked,
            preferred_radius=np.inf,
            minimum_radius=MINIMUM_TURN_RADIUS_M,
            max_shift=ALIGNMENT_ALLOWANCE_M,
            error=TURN_CHORD_ERROR_M,
            guard=guard,
        )
    )
    if not arcs:
        return axis
    curve = shapely.LineString(
        np.vstack([arcs.get(i, point) for i, point in enumerate(xy)])
    )
    return curve if curve.is_simple else axis


def _turnout(arms, allowance, tracks, paired, fit_exit):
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

    def clear(arc):
        return arc is None or all(
            other in indices for other in tracks.query(arc, "dwithin", 2 * allowance)
        )

    paths = []
    original = []
    for index in exits:
        choice = join_track_axes(
            outward[stem],
            outward[index],
            allowance,
            crossover=index == exits[1]
            and indices[index] in paired
            and len(outward[index]) == 2,
        )
        if choice is None:
            return None
        original.append(choice)
        if fit_exit is not None and indices[index] not in paired:
            for fitted in fit_exit(indices[index], outward[stem], outward[index]):
                if clear(fitted[1]):
                    choice = fitted
                    break
        if not clear(choice[1]):
            return None
        paths.append(choice[0])
    if any(path is not old[0] for path, old in zip(paths, original, strict=True)):
        shared = common_switch_stem(*paths)
        tails = [substring(path, shared, path.length) for path in paths]
        if shared == 0 or tails[0].intersects(tails[1]):
            if not all(clear(arc) for _, arc in original):
                return None
            paths = [path for path, _ in original]
    return Turnout(indices, *paths)


def _split_arms(line):
    xy = np.asarray(line.coords)
    knots = np.r_[0, np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))]
    middle = knots[-1] / 2
    segment = np.searchsorted(knots, middle) - 1
    start, end = knots[segment : segment + 2]
    if min(middle - start, end - middle) <= TURN_CHORD_ERROR_M:
        middle = (start + end) / 2
    return substring(line, 0, middle), substring(line, middle, line.length)


def turnout_centre(arms):
    junction = set.intersection(*({nodes[0], nodes[-1]} for nodes, _ in arms))
    if len(junction) != 1:
        return None
    nodes, line = arms[0]
    return shapely.Point(line.coords[0 if nodes[0] in junction else -1])


def course_ends(courses):
    ends = defaultdict(list)
    for index, (nodes, _) in enumerate(courses):
        for endpoint, side in ((nodes[0], 0), (nodes[-1], 1)):
            if endpoint.cut is None:
                ends[endpoint].append((index, side))
    return ends


def four_arm_junctions(courses, ends):
    for arms in ends.values():
        if len(arms) == 4:
            i, side = arms[0]
            yield shapely.Point(courses[i][1].coords[-side]), arms


def _diamond(arms, pairs_by_course, allowance):
    outward = dict(arms)
    choices = [
        join_track_axes(outward[a], outward[b], allowance) for a, b in pairs_by_course
    ]
    if any(choice is None for choice in choices):
        return None
    axes = tuple(choice[0] for choice in choices)
    if axes[0].crosses(axes[1]) and axes[0].intersection(axes[1]).geom_type == "Point":
        return RailDiamond(frozenset(outward), axes)
    return None


def _diamond_pairs(courses, ends, paths):
    crossings = {node: arms for node, arms in ends.items() if len(arms) == 4}
    through = defaultdict(set)
    for nodes in paths if crossings else ():
        for a, centre, b in zip(nodes, nodes[1:], nodes[2:]):
            if centre in crossings and a != b:
                through[centre].add(frozenset((a, b)))
    for node, arms in crossings.items():
        neighbours = {
            courses[index][0][1 if end == 0 else -2]: index for index, end in arms
        }
        pairs = through[node]
        if (
            len(neighbours) == 4
            and len(pairs) == 2
            and set().union(*pairs) == neighbours.keys()
        ):
            yield (
                node,
                sorted(
                    tuple(sorted(neighbours[adjacent] for adjacent in pair))
                    for pair in pairs
                ),
            )


def track_layout(
    courses,
    allowance,
    *,
    paths=(),
    continuities=(),
    fit_exit=None,
    allow_crossovers=True,
):
    courses = tuple(courses)
    ends = course_ends(courses)
    pairs = dict(
        _diamond_pairs(courses, ends, chain((p.nodes for p in paths), continuities))
    )
    candidates = {
        node: arms for node, arms in ends.items() if len(arms) == 3 or node in pairs
    }
    lines = tuple(line for _, line in courses)
    if not candidates:
        return TrackLayout(lines, ())
    incidence = Counter(index for arms in candidates.values() for index, _ in arms)
    split = {
        index: _split_arms(lines[index]) for index in incidence if incidence[index] > 1
    }
    paired = split.keys() - {index for node in pairs for index, _ in ends[node]}
    if not allow_crossovers:
        paired = set()
    tracks = shapely.STRtree(lines)
    used = defaultdict(set)
    turnouts, diamonds = [], []
    for node, arms in candidates.items():
        local = []
        for index, side in arms:
            line = split[index][side] if index in split else lines[index]
            xy = np.asarray(line.coords)
            local.append((index, xy if side == 0 else xy[::-1]))
        if node in pairs:
            diamond = _diamond(local, pairs[node], allowance)
            if diamond is None:
                continue
            diamonds.append(diamond)
        else:
            turn = _turnout(local, allowance, tracks, paired, fit_exit)
            if turn is None:
                continue
            turnouts.append(turn)
        for index, side in arms:
            used[index].add(side)
    ordinary = []
    for index, line in enumerate(lines):
        if index not in used:
            ordinary.append(line)
        elif index in split:
            ordinary.extend(
                part
                for side, part in enumerate(split[index])
                if side not in used[index]
            )
    return TrackLayout(tuple(ordinary), tuple(turnouts), tuple(diamonds))
