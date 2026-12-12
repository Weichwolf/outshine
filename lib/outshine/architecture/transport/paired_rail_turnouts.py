"""Uncross two competing station forks before fitting their deck approaches."""

from collections import defaultdict
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from .rail_deck_alignment import terminal_modes_for
from .rail_hardware import RailRecipe
from .rail_parameters import BALLAST_WIDTH
from .rail_turnouts import (
    MINIMUM_TURN_RADIUS_M,
    TURN_CHORD_ERROR_M,
    TrackLayout,
    Turnout,
    course_ends,
)
from .rail_vehicle import CAR_LENGTH_M, passenger_clearance
from .road_connection import cubic_road_connection
from .shared_rail import anchor_adjustment, deck_ballast_anchors, fit_rail_bed


@dataclass(frozen=True)
class _Exit:
    member: int
    approach: shapely.LineString
    track: shapely.LineString
    gauge: float


@dataclass(frozen=True)
class _Fork:
    stem: shapely.LineString
    member: int
    main: _Exit
    branch: _Exit

    @property
    def members(self):
        return self.member, self.main.member, self.branch.member


def _pairs(courses, decks, terminals):
    ports = {}
    for i, deck in enumerate(decks):
        for track in deck.tracks:
            for axis in (track, track.reverse()):
                point = axis.coords[0]
                if point in terminals:
                    recipe = (
                        deck.track_recipe(track)
                        if hasattr(deck, "track_recipe")
                        else RailRecipe()
                    )
                    ports[point] = (
                        (i, axis, recipe.gauge_m) if point not in ports else None
                    )
    groups = defaultdict(list)
    for arms in course_ends(courses).values():
        if len(arms) != 3:
            continue
        exits = {}
        stem = None
        for index, side in arms:
            axis = courses[index][1]
            if side:
                axis = axis.reverse()
            port = ports.get(axis.coords[-1])
            if port is None:
                stem = (axis.reverse(), index)
            else:
                exits[port[0]] = _Exit(index, axis, port[1], port[2])
        if stem is not None and len(exits) == 2:
            groups[tuple(sorted(exits))].append((stem, exits))
    for keys, forks in groups.items():
        if len(forks) != 2:
            continue
        (first, left), (second, right) = forks
        for i, j in (keys, keys[::-1]):
            if left[i].approach.crosses(right[j].approach):
                # Keep the outer arms. Each inner arm now joins the stem
                # on its own side of the crossing, serving the same deck.
                yield (
                    _Fork(*first, left[j], right[j]),
                    _Fork(*second, right[i], left[i]),
                )
                break


def _connected_stems(pair, candidates):
    # Projected routes can continue across several mapped course boundaries.
    # Claim only intact approaches and their unique upstream continuations.
    claimed = set()
    result = []
    for fork in pair:
        node = fork.stem.coords[-1]
        ends = {
            port.track.coords[0]
            for other in pair
            for port in (other.main, other.branch)
            if port.approach.coords[0] == node
        }
        incoming = []
        for line in candidates:
            if node not in (line.coords[0], line.coords[-1]):
                continue
            inward = line if line.coords[-1] == node else line.reverse()
            if inward.coords[0] in ends:
                ends.remove(inward.coords[0])
            else:
                incoming.append(inward)
            claimed.add(line)
        if ends or len(incoming) != 1:
            return (), set()
        result.append(replace(fork, stem=incoming[0]))
    return result, claimed


def _curve(start, end, handles):
    return cubic_road_connection(
        start,
        end,
        handles=handles,
        minimum_radius_m=MINIMUM_TURN_RADIUS_M,
        error_m=TURN_CHORD_ERROR_M,
    )


def _layout(fork, recipe):
    main = fork.main.approach
    stem = fork.stem
    exits = (fork.main, fork.branch)
    if any(port.gauge != recipe.gauge_m for port in exits):
        return None
    if (
        stem.geom_type != "LineString"
        or stem.is_empty
        or stem.coords[-1] != main.coords[0]
    ):
        return None
    a, p = np.array(stem.coords[-2:])
    h = (p - a) / np.linalg.norm(p - a)
    v = main.coords[1] - p
    v /= np.linalg.norm(v)
    if h @ v <= 0:
        return None
    run = min(np.linalg.norm(p - port.track.coords[0]) for port in exits) / 2
    joint = p + (h + v) * run / 2
    ramp = _curve((p, h), (joint, v), (1 / 3, 1 / 3))
    if ramp is None:
        return None
    paths = []
    for port in exits:
        end, after = np.array(port.track.coords[:2])
        u = (after - end) / np.linalg.norm(after - end)
        nose = end - recipe.sleeper_width_m * u
        lead = _curve((joint, v), (nose, u), (0.4, 0.25))
        if lead is None:
            return None
        line = shapely.LineString(
            [*stem.coords[:-1], *ramp.coords[:-1], *lead.coords, end]
        )
        if not line.is_simple:
            return None
        paths.append(line)
    return TrackLayout((), (Turnout(fork.members, *paths),))


def _sweep(layout, fork, area):
    paths = []
    for line, port in zip(layout.axes, (fork.main, fork.branch), strict=True):
        span = substring(port.track, 0, CAR_LENGTH_M)
        path = shapely.LineString([*line.coords, *list(span.coords)[1:]])
        paths.extend((path, path.reverse()))
    return passenger_clearance(area, paths, step=0.25)


def paired_turnouts(
    courses,
    candidates,
    decks,
    terminals,
    extent,
    obstacles,
    height,
    tunnels,
    overpasses,
    design_for,
):
    if len(decks) < 2 or len(terminals) < 4:
        return
    blocked = None
    for pair in _pairs(courses, decks, terminals):
        pair, claimed = _connected_stems(pair, candidates)
        if not pair:
            continue
        if blocked is None:
            blocked = shapely.union_all(obstacles)
            modes = terminal_modes_for(courses)
        designs = {design_for(courses[i][1]) for fork in pair for i in fork.members}
        if None in designs or len(designs) != 1:
            continue
        recipe = designs.pop().track
        layouts = [_layout(fork, recipe) for fork in pair]
        if None in layouts:
            continue
        areas = [
            shapely.union_all(
                shapely.buffer(
                    lay.axes, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
                )
            )
            for lay in layouts
        ]
        area = areas[0].union(areas[1])
        sweeps = [
            _sweep(lay, fork, area) for lay, fork in zip(layouts, pair, strict=True)
        ]
        if any(s.is_empty for s in sweeps) or sweeps[0].intersects(sweeps[1]):
            continue
        fitted = []
        for i, layout in enumerate(layouts):
            outline = areas[i].difference(
                sweeps[1 - i]
                .buffer(2 * TURN_CHORD_ERROR_M)
                .simplify(TURN_CHORD_ERROR_M)
            )
            if fitted:
                outline = outline.difference(
                    fitted[0].formation.footprint.buffer(TURN_CHORD_ERROR_M)
                )
            if (
                outline.geom_type != "Polygon"
                or not extent.covers(outline)
                or outline.intersection(blocked).area > 1e-6
                or not outline.buffer(1e-6).covers(shapely.MultiLineString(layout.axes))
            ):
                break
            anchors = deck_ballast_anchors(layout.axes, outline, decks, modes)
            if len(anchors) != 2:
                break
            bed = fit_rail_bed(
                outline,
                layout,
                layout.axes,
                height,
                tunnels,
                overpasses,
                anchors=anchors,
                recipe=recipe,
                approach_adjustment_m=anchor_adjustment(anchors, height),
            )
            if bed is None:
                break
            fitted.append(bed)
        if len(fitted) == 2:
            blocked = shapely.union_all(
                [blocked, *(bed.formation.footprint for bed in fitted)]
            )
            yield tuple(bed.product() for bed in fitted), claimed
