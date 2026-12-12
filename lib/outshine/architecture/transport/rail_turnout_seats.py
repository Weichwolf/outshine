import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.polygons import polygonal_area

from .rail_ballast import SPACING_M
from .rail_diamond_geometry import ballast_area
from .rail_junction_beds import RailJunctionContact, fit_rail_junction_bed
from .rail_linked_turnouts import linked_turnout
from .rail_parameters import BALLAST_WIDTH, MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE
from .rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    STEM_TOLERANCE_M,
    TrackLayout,
    Turnout,
    round_exit_bends,
)


def _approach(axis, pivot, indices, ends, replaced, recipe):
    band = axis.buffer(STEM_TOLERANCE_M)
    before, after = [], []
    for i in indices:
        owner, tail, formation = ends[i]
        if owner in replaced or formation.gauge_m != recipe.gauge_m:
            continue
        entry, next_point = np.asarray(tail.coords[:2])
        reach = min(
            recipe.sleeper_spacing_m * 2, np.linalg.norm(next_point - entry) / 2
        )
        cut = tail.interpolate(reach)
        if not band.covers(shapely.LineString((cut, shapely.Point(next_point)))):
            continue
        station = axis.project(shapely.Point(entry))
        at = axis.project(cut)
        if any(end.dwithin(cut, BALLAST_WIDTH) for end in formation.open_ends):
            continue
        match = (at, owner, substring(tail, reach, tail.length))
        if at < station <= pivot + STEM_TOLERANCE_M:
            before.append(match)
        elif station < at and station >= pivot - STEM_TOLERANCE_M:
            after.append(match)
    if len(before) == len(after) == 1 and before[0][1] != after[0][1]:
        return before[0], after[0]
    return None


def _transition_windows(axis, approaches, formations):
    (start, _, leading), (stop, _, trailing) = approaches
    yield substring(axis, start, stop), leading, trailing
    band = axis.buffer(STEM_TOLERANCE_M)
    reach = SPACING_M / 2
    while reach <= MAXIMUM_RAIL_GRADE / MAXIMUM_GRADE_CHANGE:
        extended = []
        for _, owner, tail in approaches:
            retained = _cut_tail(tail, reach, formations[owner][0])
            if retained is None or not band.covers(substring(tail, 0, reach)):
                return
            extended.append(
                (axis.project(shapely.Point(retained.coords[0])), owner, retained)
            )
        (start, _, leading), (stop, _, trailing) = extended
        coordinates = np.array(substring(axis, start, stop).coords)
        coordinates[0] = leading.coords[0]
        coordinates[-1] = trailing.coords[0]
        yield shapely.LineString(coordinates), leading, trailing
        reach *= 2


def _cut_tail(tail, distance, formation):
    if distance <= 0 or tail.length <= distance + SPACING_M:
        return None
    cut = tail.interpolate(distance)
    if any(edge.dwithin(cut, BALLAST_WIDTH) for edge in formation.open_ends):
        return None
    return substring(tail, distance, tail.length)


def _branch_span(terminal, direction, arms):
    # Between two turnouts the layout stops halfway along the shared course.
    for _, line in arms:
        if not line.dwithin(terminal, STEM_TOLERANCE_M):
            continue
        station = line.project(terminal)
        if min(station, line.length - station) <= STEM_TOLERANCE_M:
            continue
        for limit in (0, line.length):
            span = substring(line, station, limit)
            delta = np.subtract(span.coords[1], terminal.coords[0])
            if (
                delta @ direction > 0
                and abs(delta @ (direction[::-1] * [-1, 1])) <= STEM_TOLERANCE_M
            ):
                return shapely.LineString([terminal, span.coords[1]])
    return terminal


def _switch_windows(turn, approaches, index, ends, replaced, formations, recipe, arms):
    (_, a, inlet), (_, b, outlet) = approaches
    prev, end = np.asarray(turn.branch.coords[-2:])
    direction = end - prev
    direction /= np.linalg.norm(direction)
    normal = direction[::-1] * [-1, 1]
    terminal = shapely.Point(end)
    span = _branch_span(terminal, direction, arms)
    aligned = []
    for j in index.query(span, "dwithin", BALLAST_WIDTH):
        owner, tail, bed = ends[j]
        if owner in (a, b) or owner in replaced or bed.gauge_m != recipe.gauge_m:
            continue
        entry, following = np.asarray(tail.coords[:2])
        if (following - entry) @ direction <= 0:
            continue
        if not terminal.dwithin(
            shapely.Point(entry), BALLAST_WIDTH
        ) and not span.dwithin(shapely.Point(following), STEM_TOLERANCE_M):
            continue
        if abs((entry - end) @ normal) <= STEM_TOLERANCE_M:
            aligned.append((owner, tail, bed))
    if len(aligned) != 1:
        return
    c, exit_axis, exit_bed = aligned[0]
    distance = outlet.project(terminal)
    if distance <= 0:
        return
    corridor = turn.main.buffer(ALIGNMENT_ALLOWANCE_M)
    reach = 2 * SPACING_M
    while reach <= MAXIMUM_RAIL_GRADE / MAXIMUM_GRADE_CHANGE:
        leading = _cut_tail(inlet, reach, formations[a][0])
        trailing = _cut_tail(outlet, distance + reach, formations[b][0])
        branch_tail = _cut_tail(exit_axis, reach, exit_bed)
        if leading is None or trailing is None or branch_tail is None:
            return
        if not corridor.covers(substring(inlet, 0, reach)) or not corridor.covers(
            substring(outlet, 0, distance + reach)
        ):
            return
        tip = np.asarray(branch_tail.coords[0])
        if (tip - end) @ direction <= 0 or abs((tip - end) @ normal) > STEM_TOLERANCE_M:
            return
        start = shapely.Point(leading.coords[0])
        stop = shapely.Point(trailing.coords[0])
        main = substring(turn.main, turn.main.project(start), turn.main.project(stop))
        branch = substring(turn.branch, turn.branch.project(start), turn.branch.length)
        main = shapely.LineString([start, *main.coords[1:-1], stop])
        branch = shapely.LineString([start, *branch.coords[1:-1], tip])
        if not main.is_simple or not branch.is_simple:
            return
        branch = round_exit_bends(branch, BALLAST_WIDTH)
        switch = Turnout(turn.members, main, branch)
        yield (
            TrackLayout((), (switch,)),
            (
                RailJunctionContact(a, main, leading),
                RailJunctionContact(b, main.reverse(), trailing),
                RailJunctionContact(c, branch.reverse(), branch_tail),
            ),
        )
        reach *= 2


def _windows(
    turn, axis, approaches, index, ends, replaced, formations, design_for, recipe, arms
):
    if axis is turn.main:
        branch_design = design_for(turn.branch)
        if branch_design is not None and branch_design.track == recipe:
            yield from _switch_windows(
                turn, approaches, index, ends, replaced, formations, recipe, arms
            )
    a, b = (owner for _, owner, _ in approaches)
    for link, leading, trailing in _transition_windows(axis, approaches, formations):
        yield (
            TrackLayout((link,), ()),
            (
                RailJunctionContact(a, link, leading),
                RailJunctionContact(b, link.reverse(), trailing),
            ),
        )


def _keeps_portal_end(lead, outline, contacts):
    if not outline.covers(shapely.Point(lead.coords[-1])):
        return False
    for contact in contacts:
        tail = contact.tail
        start, stop = shapely.points([tail.coords[0], tail.coords[-1]])
        if not lead.dwithin(start, STEM_TOLERANCE_M) or not lead.dwithin(
            stop, STEM_TOLERANCE_M
        ):
            continue
        cut, retained = lead.project(start), lead.project(stop)
        if not STEM_TOLERANCE_M < retained < cut:
            continue
        if tail.hausdorff_distance(substring(lead, retained, cut)) > STEM_TOLERANCE_M:
            continue
        if outline.intersection(substring(lead, 0, cut)).length <= STEM_TOLERANCE_M:
            return True
    return False


def _blocks_tunnel(outline, tunnel_leads, contacts):
    for i in tunnel_leads.query(outline, "intersects"):
        lead = tunnel_leads.geometries[i]
        if outline.intersection(
            lead
        ).length > STEM_TOLERANCE_M and not _keeps_portal_end(lead, outline, contacts):
            return True
    return False


def connect_turnout_routes(
    formations,
    turnouts,
    courses,
    extent,
    height,
    blocked,
    tunnels,
    overpasses,
    tunnel_leads,
    design_for,
):
    def seat(turns, reserved, linked):
        return _seat(
            formations,
            turns,
            courses,
            extent,
            height,
            reserved,
            tunnels,
            overpasses,
            tunnel_leads,
            design_for,
            linked,
        )

    # Reindex retained beds once, after the first switches have trimmed their exits.
    fitted, reserved = seat(turnouts, blocked, False)
    if not fitted:
        return
    shared = {i for members in fitted for i in members}
    pending = [
        t
        for t in turnouts
        if t.members not in fitted and shared.intersection(t.members)
    ]
    if pending:
        seat(pending, reserved, True)


def _seat(
    formations,
    turnouts,
    courses,
    extent,
    height,
    blocked,
    tunnels,
    overpasses,
    tunnel_leads,
    design_for,
    linked,
):
    fitted = set()
    ends = []
    for i, (formation, _) in enumerate(formations):
        if formation.running_axes or formation.deck_hardware:
            continue
        axis = shapely.LineString(formation.centreline)
        ends.extend((i, tail, formation) for tail in (axis, axis.reverse()))
    index = shapely.STRtree([shapely.Point(tail.coords[0]) for _, tail, _ in ends])
    formation_areas = shapely.STRtree([bed.footprint for bed, _ in formations])
    replaced = {}
    for turn in turnouts:
        arms = [courses[i] for i in turn.members]
        junction = set.intersection(*({nodes[0], nodes[-1]} for nodes, _ in arms))
        if len(junction) != 1:
            continue
        nodes, line = arms[0]
        centre = shapely.Point(line.coords[0 if nodes[0] in junction else -1])
        nearby = index.query(centre, "dwithin", 2 * BALLAST_WIDTH)
        if len(nearby) < 2:
            continue
        for axis in (turn.main,) if linked else (turn.main, turn.branch):
            design = design_for(axis)
            if design is None:
                continue
            recipe = design.track
            if linked:
                branch = design_for(turn.branch)
                if branch is None or branch.track != recipe:
                    break
                windows = linked_turnout(turn, centre, index, ends, replaced, recipe)
            else:
                approaches = _approach(
                    axis, axis.project(centre), nearby, ends, replaced, recipe
                )
                if approaches is None:
                    continue
                windows = _windows(
                    turn,
                    axis,
                    approaches,
                    index,
                    ends,
                    replaced,
                    formations,
                    design_for,
                    recipe,
                    arms,
                )
            for layout, contacts in windows:
                outline = ballast_area(layout.axes)
                if _blocks_tunnel(outline, tunnel_leads, contacts):
                    continue
                seated = fit_rail_junction_bed(
                    layout,
                    formations,
                    contacts[0].owner,
                    (),
                    contacts,
                    extent,
                    blocked,
                    height,
                    tunnels,
                    overpasses,
                    recipe,
                    formation_areas=formation_areas,
                )
                if seated is not None:
                    fitted.add(turn.members)
                    replaced.update(seated)
                    blocked = polygonal_area(blocked.union(outline, grid_size=1e-6))
                    break
            else:
                continue
            break
    for i, pieces in sorted(replaced.items(), reverse=True):
        formations[i : i + 1] = pieces
    return fitted, blocked
