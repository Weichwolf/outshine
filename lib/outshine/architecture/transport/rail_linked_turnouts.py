"""Join a retained switch stem to two independently trimmed exits."""

import shapely
from shapely.ops import substring

from .rail_ballast import SPACING_M
from .rail_junction_beds import RailJunctionContact
from .rail_parameters import BALLAST_WIDTH, MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE
from .rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    STEM_TOLERANCE_M,
    TrackLayout,
    Turnout,
    turnout_centre,
)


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


def linked_turnout(turn, centre, index, ends, replaced, recipe, *, approaches=None):
    def matches(axis, inlet=False):
        return list(
            _matches(axis, centre, index, ends, replaced, recipe.gauge_m, inlet=inlet)
        )

    if approaches is None:
        stems = matches(turn.main, True)
        if len(stems) != 1:
            return
        a, stem, _ = stems[0]
    else:
        _, a, stem = approaches[0]
    axes = (turn.main, turn.branch)
    main, branch = map(matches, axes)
    exits = []
    for choices, other in ((main, branch), (branch, main)):
        # Near the toe a bed can match both arms. Reserve a forced exit first.
        if len(choices) > 1:
            if len(other) != 1:
                return
            choices = [exit_ for exit_ in choices if exit_[0] != other[0][0]]
            if len(choices) != 1:
                return
        exits.extend(choices)
    if not exits or any(owner == a for owner, _, _ in exits):
        return
    owners = {owner for owner, _, _ in exits}
    if approaches is not None and (len(owners) != 2 or approaches[1][1] not in owners):
        return
    if len(owners) == 1:
        # Both arms can follow the same bed near the toe. Require a unique
        # tangent beyond the switch before keeping a single through path.
        _, line, _ = exits[0]
        witness = substring(line, SPACING_M, 2 * SPACING_M)
        axes = tuple(
            axis for axis in axes if axis.buffer(STEM_TOLERANCE_M).covers(witness)
        )
        if len(axes) != 1:
            return
        exits = exits[:1]
    cut = min(recipe.sleeper_spacing_m, stem.length / 2)
    reach = max(centre.distance(shapely.Point(line.coords[0])) for _, line, _ in exits)
    # Keep the shortest joint that fits. Allow a full grade transition on retry.
    pad = (2 if len(axes) == 1 else 1) * SPACING_M
    while pad <= MAXIMUM_RAIL_GRADE / MAXIMUM_GRADE_CHANGE:
        if cut + SPACING_M > stem.length:
            return
        yield from _joint(turn, centre, a, stem, axes, exits, reach + pad, cut)
        cut = pad
        pad *= 2


def _joint(turn, centre, a, stem, axes, exits, reach, cut):
    leading = substring(stem, cut, stem.length)
    if not turn.branch.dwithin(shapely.Point(leading.coords[0]), STEM_TOLERANCE_M):
        return
    paths = []
    contacts = []
    for axis, (owner, line, bed) in zip(axes, exits, strict=True):
        trim = reach - centre.distance(shapely.Point(line.coords[0]))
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
    layout = (
        TrackLayout(tuple(paths), ())
        if len(paths) == 1
        else TrackLayout((), (Turnout(turn.members, *paths),))
    )
    yield layout, (RailJunctionContact(a, paths[0], leading), *contacts)


def portal_throats(turnouts, courses, portal_exits):
    """Find successive switches whose shared leg feeds two platform tracks."""
    if not portal_exits:
        return {}
    stems = {t.main.coords[0]: t for t in turnouts}
    pairs = {}
    for first in turnouts:
        second = stems.get(first.main.coords[-1])
        if second is None or len(set(first.members).intersection(second.members)) != 1:
            continue
        arms = [courses[i] for i in first.members]
        centre = turnout_centre(arms)
        if centre is None:
            continue
        nodes, line = arms[0]
        node = nodes[0] if line.coords[0] == centre.coords[0] else nodes[-1]
        leads = portal_exits.get((node, centre.coords[0]), ())
        if len(leads) == 1:
            pairs[second.members] = first, second, leads[0]
    return pairs


def _throat_tracks(first, lead, index, ends, excluded, recipe):
    junction = shapely.Point(lead.coords[-1])
    corridor = lead.buffer(STEM_TOLERANCE_M)
    common = first.main.buffer(STEM_TOLERANCE_M).intersection(
        first.branch.buffer(STEM_TOLERANCE_M)
    )
    portals, entries = [], []
    for i in index.query(junction, "dwithin", 2 * BALLAST_WIDTH):
        owner, line, bed = ends[i]
        if owner in excluded or bed.gauge_m != recipe.gauge_m:
            continue
        if corridor.covers(line):
            portals.append((owner, line))
        elif not bed.open_ends and common.covers(line):
            start, stop = shapely.points([line.coords[0], line.coords[-1]])
            if first.main.project(start) > first.main.project(stop):
                entries.append((owner, line))
    if len(entries) == len(portals) == 1:
        return entries[0], portals[0]
    return None


def fit_throat_windows(pair, switch, contacts, index, ends, replaced, recipe):
    """Refit unanchored approaches as one bed while keeping the portal track."""
    first, second, lead = pair
    inlet, left, right = contacts
    consumed = {c.owner for c in contacts}
    if len(consumed) != 3:
        return
    join = shapely.Point(switch.main.coords[0])
    link = substring(second.main, 0, second.main.project(join))
    if link.geom_type != "LineString" or not link.dwithin(join, STEM_TOLERANCE_M):
        return

    def extend(axis):
        return shapely.LineString([*link.coords[:-1], *axis.coords])

    local = Turnout(switch.members, extend(switch.main), extend(switch.branch))
    if (
        not shapely.union_all([first.main, link])
        .buffer(ALIGNMENT_ALLOWANCE_M)
        .covers(inlet.tail)
    ):
        return
    tracks = _throat_tracks(first, lead, index, ends, consumed.union(replaced), recipe)
    if tracks is None:
        return
    (entry, stem), (owner, track) = tracks
    start = shapely.Point(stem.coords[-1])
    main = substring(first.main, first.main.project(start), first.main.length)
    if main.geom_type != "LineString":
        return
    split = track.intersection(
        shapely.union_all([main, local.main, local.branch]).buffer(BALLAST_WIDTH)
    )
    if split.is_empty:
        return
    reach = max(
        track.project(p) for p in shapely.points(shapely.get_coordinates(split))
    )
    pad = SPACING_M
    while pad <= MAXIMUM_RAIL_GRADE / MAXIMUM_GRADE_CHANGE:
        if reach + pad + SPACING_M >= track.length:
            return
        tail = substring(track, reach + pad, track.length)
        tip = shapely.Point(tail.coords[0])
        branch = substring(
            first.branch, first.branch.project(start), first.branch.project(tip)
        )
        if branch.geom_type == "LineString" and branch.dwithin(tip, STEM_TOLERANCE_M):
            branch = shapely.LineString([*branch.coords[:-1], tip])
            gate = Turnout(first.members, main, branch)
            layout = TrackLayout((left.tail, right.tail), (gate, local))
            yield (
                layout,
                (RailJunctionContact(owner, branch.reverse(), tail),),
                consumed | {entry},
            )
        pad *= 2
