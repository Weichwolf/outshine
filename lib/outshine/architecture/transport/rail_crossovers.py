"""Seat paired switches between retained tracks at tunnel approaches."""

import shapely
from shapely.ops import substring

from .rail_junction_beds import RailJunctionContact
from .rail_parameters import BALLAST_WIDTH
from .rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    STEM_TOLERANCE_M,
    TrackLayout,
    Turnout,
    common_switch_stem,
    crossover_pairs,
    minimum_switch_stem,
    turnout_centre,
)


def _stock_window(turn, track, owner, recipe, exit_owner=None):
    """Retain both ends of an existing track around a replacement switch."""
    axis = turn.main
    start, end = (track.project(shapely.Point(axis.coords[i])) for i in (0, -1))
    if start > end:
        if exit_owner is not None:
            return None
        track = track.reverse()
        start, end = track.length - start, track.length - end
    # Leave a full bed width on each side of the contact for the grade transition.
    margin = 2 * BALLAST_WIDTH
    start += margin
    end -= margin
    if end <= start:
        return None
    left, right = track.interpolate(start), track.interpolate(end)
    a, b = axis.project(left), axis.project(right)
    stem = common_switch_stem(axis, turn.branch)
    if not a + minimum_switch_stem(recipe) < stem < b - BALLAST_WIDTH:
        return None
    main = substring(axis, a, b)
    if main.hausdorff_distance(substring(track, start, end)) > ALIGNMENT_ALLOWANCE_M:
        return None
    if not all(axis.dwithin(p, STEM_TOLERANCE_M) for p in (left, right)):
        return None
    main = shapely.LineString([left.coords[0], *main.coords[1:-1], right.coords[0]])
    branch = substring(turn.branch, turn.branch.project(left), turn.branch.length)
    branch = shapely.LineString([left.coords[0], *branch.coords[1:]])
    return Turnout(turn.members, main, branch), (
        RailJunctionContact(owner, main, substring(track, start, 0)),
        RailJunctionContact(
            owner if exit_owner is None else exit_owner,
            main.reverse(),
            substring(track, end, track.length),
        ),
    )


def _split_stock(turn, courses, tracks, recipe):
    pivot = turnout_centre([courses[i] for i in turn.members])
    if pivot is None:
        return None
    ends = [[], []]
    station = turn.main.project(pivot)
    for owner, line in tracks:
        for tail in (line, line.reverse()):
            tip = shapely.Point(tail.coords[0])
            if not pivot.dwithin(tip, 2 * BALLAST_WIDTH):
                continue
            if not turn.main.dwithin(tip, ALIGNMENT_ALLOWANCE_M):
                continue
            side = turn.main.project(tail.interpolate(BALLAST_WIDTH)) > station
            ends[side].append((owner, tail))
    if any(len(side) != 1 for side in ends):
        return None
    (a, left), (b, right) = (side[0] for side in ends)
    if a == b:
        return None
    stock = shapely.LineString([*left.coords[::-1], *right.coords])
    match = _stock_window(turn, stock, a, recipe, b)
    if match is None:
        return None
    _, (first, last) = match
    if first.tail.length >= left.length or last.tail.length >= right.length:
        return None
    return match


def portal_crossovers(
    turnouts, courses, leads, formations, areas, replaced, design_for
):
    """Propose a joint replacement only where both stock tracks are unambiguous."""
    for pair, link in crossover_pairs(turnouts):
        if not any(
            leads.query(turn.main, "dwithin", STEM_TOLERANCE_M).size for turn in pair
        ):
            continue
        designs = [
            design_for(axis) for turn in pair for axis in (turn.main, turn.branch)
        ]
        if any(d is None or d.track != designs[0].track for d in designs):
            continue
        recipe = designs[0].track
        seats = []
        for turn in pair:
            matches = []
            tracks = []
            for i in areas.query(turn.main, "dwithin", ALIGNMENT_ALLOWANCE_M):
                bed = formations[i][0]
                if (
                    i in replaced
                    or bed.running_axes
                    or bed.deck_hardware
                    or bed.open_ends
                    or bed.gauge_m != recipe.gauge_m
                ):
                    continue
                track = shapely.LineString(bed.centreline)
                tracks.append((i, track))
                match = _stock_window(turn, track, i, recipe)
                if match is not None:
                    matches.append(match)
            if not matches:
                split = _split_stock(turn, courses, tracks, recipe)
                if split is not None:
                    matches.append(split)
            if len(matches) != 1:
                break
            seats.append(matches[0])
        if len(seats) != 2:
            continue
        (first, a), (second, b) = seats
        if {c.owner for c in a}.intersection(c.owner for c in b):
            continue
        # A previous clearance pass may already have built the middle of the link.
        connector = courses[link][1]
        band = connector.buffer(recipe.gauge_m / 2)
        consumed = []
        for i in areas.query(connector, "intersects"):
            bed = formations[i][0]
            if i in replaced or bed.running_axes or bed.deck_hardware or bed.open_ends:
                continue
            line = shapely.LineString(bed.centreline)
            if (
                bed.gauge_m == recipe.gauge_m
                and band.covers(line)
                and not line.dwithin(connector.boundary, BALLAST_WIDTH)
            ):
                consumed.append(i)
        yield TrackLayout((), (first, second)), a + b, recipe, consumed
