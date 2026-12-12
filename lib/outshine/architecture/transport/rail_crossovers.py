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
)


def _stock_window(turn, track, owner, recipe):
    """Retain both ends of an existing track around a replacement switch."""
    axis = turn.main
    start, end = (track.project(shapely.Point(axis.coords[i])) for i in (0, -1))
    if start > end:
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
        RailJunctionContact(owner, main.reverse(), substring(track, end, track.length)),
    )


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
            for i in areas.query(turn.main, "intersects"):
                bed = formations[i][0]
                if (
                    i in replaced
                    or bed.running_axes
                    or bed.deck_hardware
                    or bed.open_ends
                    or bed.gauge_m != recipe.gauge_m
                ):
                    continue
                match = _stock_window(
                    turn, shapely.LineString(bed.centreline), i, recipe
                )
                if match is not None:
                    matches.append(match)
            if len(matches) != 1:
                break
            seats.append(matches[0])
        if len(seats) != 2:
            continue
        (first, a), (second, b) = seats
        if a[0].owner == b[0].owner:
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
