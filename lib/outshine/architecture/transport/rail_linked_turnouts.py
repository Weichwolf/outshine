"""Join a retained switch stem to two independently trimmed exits."""

import shapely
from shapely.ops import substring

from .rail_ballast import SPACING_M
from .rail_junction_beds import RailJunctionContact
from .rail_parameters import BALLAST_WIDTH
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M, STEM_TOLERANCE_M, TrackLayout, Turnout


def _matches(axis, centre, index, ends, replaced, gauge, *, inlet=False):
    pivot = axis.project(centre)
    band = axis.buffer(STEM_TOLERANCE_M if inlet else ALIGNMENT_ALLOWANCE_M)
    for i in index.query(axis, "dwithin", ALIGNMENT_ALLOWANCE_M):
        owner, tail, bed = ends[i]
        if owner in replaced or bed.gauge_m != gauge:
            continue
        start = shapely.Point(tail.coords[0])
        station = axis.project(start)
        if inlet:
            if not bed.open_ends or not centre.dwithin(start, 2 * BALLAST_WIDTH):
                continue
            if any(edge.dwithin(start, STEM_TOLERANCE_M) for edge in bed.open_ends):
                continue
            if station > pivot + STEM_TOLERANCE_M:
                continue
        elif station < pivot - STEM_TOLERANCE_M:
            continue
        first = shapely.LineString(tail.coords[:2])
        if not band.covers(first):
            continue
        forward = axis.project(shapely.Point(first.coords[-1])) > station
        if forward != inlet:
            yield owner, tail, bed


def _link(axis, leading, trailing):
    start = shapely.Point(leading.coords[0])
    stop = shapely.Point(trailing.coords[0])
    part = substring(axis, axis.project(start), axis.project(stop))
    return shapely.LineString([start, *part.coords[1:-1], stop])


def linked_turnout(turn, centre, index, ends, replaced, recipe):
    def matches(axis, inlet=False):
        return list(
            _matches(axis, centre, index, ends, replaced, recipe.gauge_m, inlet=inlet)
        )

    stems = matches(turn.main, True)
    if len(stems) != 1:
        return
    a, stem, _ = stems[0]
    exits = []
    for axis in (turn.main, turn.branch):
        choices = matches(axis)
        if len(choices) != 1:
            return
        exits.append(choices[0])
    if len({a, *(owner for owner, _, _ in exits)}) != 3:
        return
    cut = min(recipe.sleeper_spacing_m, stem.length / 2)
    if stem.length - cut < SPACING_M:
        return
    leading = substring(stem, cut, stem.length)
    if not turn.branch.dwithin(shapely.Point(leading.coords[0]), STEM_TOLERANCE_M):
        return
    reach = max(centre.distance(shapely.Point(line.coords[0])) for _, line, _ in exits)
    paths = []
    contacts = []
    for axis, (owner, line, bed) in zip((turn.main, turn.branch), exits, strict=True):
        trim = reach - centre.distance(shapely.Point(line.coords[0])) + SPACING_M
        if line.length <= trim + SPACING_M:
            return
        tail = substring(line, trim, line.length)
        if not axis.buffer(ALIGNMENT_ALLOWANCE_M).covers(substring(line, 0, trim)):
            return
        if not axis.buffer(STEM_TOLERANCE_M).covers(
            substring(line, trim - SPACING_M / 2, trim)
        ):
            return
        if any(
            edge.dwithin(shapely.Point(tail.coords[0]), BALLAST_WIDTH)
            for edge in bed.open_ends
        ):
            return
        link = _link(axis, leading, tail)
        paths.append(link)
        contacts.append(RailJunctionContact(owner, link.reverse(), tail))
    layout = TrackLayout((), (Turnout(turn.members, *paths),))
    yield layout, (RailJunctionContact(a, paths[0], leading), *contacts)
