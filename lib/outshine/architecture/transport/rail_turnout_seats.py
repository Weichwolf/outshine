from itertools import combinations

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.polygons import polygonal_area

from .rail_ballast import SPACING_M
from .rail_crossovers import portal_crossovers
from .rail_inferred_turnouts import inferred_turnouts, switch_windows
from .rail_junction_beds import (
    RailJunctionContact,
    fit_rail_junction_bed,
    junction_footprint,
)
from .rail_linked_turnouts import fit_throat_windows, linked_turnout, portal_throats
from .rail_parameters import BALLAST_WIDTH, MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE
from .rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    STEM_TOLERANCE_M,
    TrackLayout,
    Turnout,
    course_ends,
    four_arm_junctions,
    join_track_axes,
    minimum_switch_stem,
    round_exit_bends,
    turnout_centre,
)


def _tangent_cut(axis, band, tail, station, reach):
    # A rounded junction may meet the straight approach several sleepers back.
    allowance = ALIGNMENT_ALLOWANCE_M + STEM_TOLERANCE_M
    if axis.distance(shapely.Point(tail.coords[0])) > allowance:
        return None
    for segment in shapely.get_parts(tail.intersection(band)):
        if segment.length < 2 * reach:
            continue
        distance = tail.project(shapely.Point(segment.coords[0])) + reach
        offset = axis.project(tail.interpolate(distance))
        if (
            substring(tail, 0, distance).hausdorff_distance(
                substring(axis, station, offset)
            )
            <= allowance
        ):
            return distance
        return None
    return None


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
        station = axis.project(shapely.Point(entry))
        cut = tail.interpolate(reach)
        if not band.covers(shapely.LineString((cut, shapely.Point(next_point)))):
            reach = _tangent_cut(axis, band, tail, station, reach)
            if reach is None or any(
                edge.dwithin(substring(tail, 0, reach), BALLAST_WIDTH)
                for edge in formation.open_ends
            ):
                continue
            cut = tail.interpolate(reach)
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
    # A short bed between switches must leave room for the second joint.
    shared = span.geom_type == "LineString" and exit_axis.length < 4 * SPACING_M
    distance = outlet.project(
        shapely.Point(exit_axis.coords[0]) if shared else terminal
    )
    if distance <= 0:
        return
    corridor = turn.main.buffer(ALIGNMENT_ALLOWANCE_M)
    reach = 2 * SPACING_M
    while reach <= MAXIMUM_RAIL_GRADE / MAXIMUM_GRADE_CHANGE:
        lead = reach + minimum_switch_stem(recipe) if shared else reach
        leading = _cut_tail(inlet, lead, formations[a][0])
        trailing = _cut_tail(outlet, distance + reach, formations[b][0])
        branch_tail = _cut_tail(exit_axis, SPACING_M if shared else reach, exit_bed)
        if leading is None or trailing is None or branch_tail is None:
            return
        if not corridor.covers(substring(inlet, 0, lead)) or not corridor.covers(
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


def _portal_exits(courses, tunnel_leads):
    # Match graph nodes as well as coordinates to keep stacked lines separate.
    if not len(tunnel_leads):
        return {}
    leads = set(tunnel_leads.geometries)
    exits = {}
    for nodes, line in courses:
        for node, lead in ((nodes[-1], line), (nodes[0], line.reverse())):
            if lead in leads:
                exits.setdefault((node, lead.coords[-1]), []).append(lead)
    return exits


def _portal_fork(turn, arms, portal_exits, index, ends, replaced, recipe):
    """Follow a split branch across a missing shared bed to its only seated exit."""
    tip = shapely.Point(turn.branch.coords[-1])
    tangent = np.subtract(*turn.branch.coords[-2:][::-1])
    span = _branch_span(tip, tangent / np.linalg.norm(tangent), arms)
    if span.geom_type != "LineString":
        return
    fork = shapely.Point(span.coords[-1])
    exits = [
        lead
        for nodes, line in arms
        for end in (0, -1)
        if line.coords[end] == span.coords[-1]
        for lead in portal_exits.get((nodes[end], line.coords[end]), ())
    ]
    if len(exits) != 2:
        return
    seated = []
    for lead in exits:
        segment = shapely.LineString(lead.coords[-2:])
        for j in index.query(segment, "dwithin", STEM_TOLERANCE_M):
            owner, tail, bed = ends[j]
            if owner in replaced or bed.gauge_m != recipe.gauge_m:
                continue
            entry = shapely.Point(tail.coords[0])
            stop = shapely.Point(tail.coords[-1])
            if entry.distance(fork) <= STEM_TOLERANCE_M or not stop.dwithin(
                shapely.Point(lead.coords[0]), STEM_TOLERANCE_M
            ):
                continue
            if (
                tail.hausdorff_distance(substring(lead, 0, lead.project(entry)))
                <= STEM_TOLERANCE_M
            ):
                seated.append((lead, entry))
    if len(seated) != 1:
        return
    lead, entry = seated[0]
    sibling = next(line for line in exits if line is not lead)
    branch = shapely.LineString([*turn.branch.coords[:-1], fork, entry])
    if branch.is_simple:
        yield Turnout(turn.members, turn.main, branch), lead, sibling


def _windows(
    turn,
    centre,
    axis,
    approaches,
    index,
    ends,
    replaced,
    formations,
    design_for,
    recipe,
    arms,
    portal_exits,
):
    other = design_for(turn.branch if axis is turn.main else turn.main)
    if other is not None and other.track == recipe:
        if axis is turn.main:
            args = approaches, index, ends, replaced, formations, recipe, arms
            for layout, contacts in _switch_windows(turn, *args):
                yield layout, contacts, None
            for extended, lead, sibling in _portal_fork(
                turn, arms, portal_exits, index, ends, replaced, recipe
            ):
                design = design_for(extended.branch)
                if design is None or design.track != recipe:
                    continue
                for layout, contacts in _switch_windows(extended, *args):
                    yield layout, contacts, (lead, sibling)
        for layout, contacts in linked_turnout(
            turn, centre, index, ends, replaced, recipe, approaches=approaches
        ):
            yield layout, contacts, None
    yield from _through_windows(axis, approaches, formations)


def _through_windows(axis, approaches, formations, fork=None):
    a, b = (owner for _, owner, _ in approaches)
    for link, leading, trailing in _transition_windows(axis, approaches, formations):
        yield (
            TrackLayout((link,), ()),
            (
                RailJunctionContact(a, link, leading),
                RailJunctionContact(b, link.reverse(), trailing),
            ),
            fork,
        )


def station_surface_joints(overpasses):
    return {
        joint for cover in overpasses for joint in getattr(cover, "surface_joints", ())
    }


def _keeps_portal_end(lead, outline, contacts, *, full_tail=False, covered=False):
    if not outline.covers(shapely.Point(lead.coords[-1])):
        return False
    for contact in contacts:
        tail = contact.tail
        if covered:
            mouth = shapely.Point(lead.coords[0])
            if not tail.dwithin(mouth, STEM_TOLERANCE_M):
                continue
            # The retained track continues under the roof past the mapped portal.
            distance = tail.project(mouth)
            if distance <= STEM_TOLERANCE_M:
                continue
            tail = substring(tail, 0, distance)
        start, stop = shapely.points([tail.coords[0], tail.coords[-1]])
        if not lead.dwithin(start, STEM_TOLERANCE_M) or not lead.dwithin(
            stop, STEM_TOLERANCE_M
        ):
            continue
        cut, retained = lead.project(start), lead.project(stop)
        if retained >= cut or (
            not (full_tail or covered) and retained <= STEM_TOLERANCE_M
        ):
            continue
        if tail.hausdorff_distance(substring(lead, retained, cut)) > STEM_TOLERANCE_M:
            continue
        if outline.intersection(substring(lead, 0, cut)).length <= STEM_TOLERANCE_M:
            return True
    return False


def _blocks_tunnel(
    outline, tunnel_leads, contacts, fork=None, *, crossover=False, surface_joints=()
):
    for i in tunnel_leads.query(outline, "intersects"):
        lead = tunnel_leads.geometries[i]
        if fork and lead == fork[1]:
            # Only the common junction end may be occupied, never the sibling portal.
            overlap = outline.intersection(lead)
            if (
                overlap.geom_type == "LineString"
                and overlap.dwithin(shapely.Point(lead.coords[-1]), STEM_TOLERANCE_M)
                and not outline.dwithin(shapely.Point(lead.coords[0]), BALLAST_WIDTH)
            ):
                continue
        if outline.intersection(
            lead
        ).length > STEM_TOLERANCE_M and not _keeps_portal_end(
            lead,
            outline,
            contacts,
            full_tail=crossover
            or (fork and lead == fork[0])
            or (
                len(contacts) == 2
                and not outline.dwithin(shapely.Point(lead.coords[0]), BALLAST_WIDTH)
            ),
            covered=lead.coords[0] in surface_joints,
        ):
            return True
    return False


def _station_fork(arms, courses, portal_exits, surface_joints, contacts):
    i, end = arms[0]
    node = courses[i][0][-end]
    point = courses[i][1].coords[-end]
    leads = portal_exits.get((node, point), ())
    if len(leads) != 2:
        return None
    covered = [lead.coords[0] in surface_joints for lead in leads]
    if sum(covered) != 1:
        return None
    chosen, sibling = leads if covered[0] else leads[::-1]
    mouth = shapely.Point(chosen.coords[0])
    if not any(tail.dwithin(mouth, STEM_TOLERANCE_M) for _, _, tail in contacts):
        return None
    return chosen, sibling


def _through_route(centre, arms, courses, index, ends, replaced, design_for):
    """Select the only compatible pair of approaches, ignoring unrelated nearby ends."""
    nearby = index.query(centre, "dwithin", 2 * BALLAST_WIDTH)
    if len(nearby) < 2:
        return None
    outward = [
        np.asarray(courses[i][1].coords)[:: -1 if side else 1] for i, side in arms
    ]
    candidate = None
    for first, second in combinations(outward, 2):
        if (first[1] - first[0]) @ (second[1] - second[0]) >= 0:
            continue
        joined = join_track_axes(first, second, ALIGNMENT_ALLOWANCE_M)
        if joined is None:
            continue
        axis, _ = joined
        design = design_for(axis)
        if design is None:
            continue
        contacts = _approach(
            axis, axis.project(centre), nearby, ends, replaced, design.track
        )
        if contacts is not None:
            if candidate is not None:
                return None
            candidate = axis, contacts, design.track
    return candidate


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
    *,
    inferred=None,
):
    ends = course_ends(courses)
    crossings = tuple(four_arm_junctions(courses, ends))
    if inferred is None:
        inferred = tuple(inferred_turnouts(courses, ends, design_for))
    if not turnouts and not crossings and not inferred:
        return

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
            crossings if linked else (),
            inferred if linked else (),
        )

    # Reindex retained beds once, after the first switches have trimmed their exits.
    fitted, reserved = seat(turnouts, blocked, False) if turnouts else (set(), blocked)
    shared = {i for members in fitted for i in members}
    pending = [
        t
        for t in turnouts
        if t.members not in fitted and shared.intersection(t.members)
    ]
    if pending or crossings or inferred:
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
    crossings,
    inferred,
):
    surface_joints = station_surface_joints(overpasses)
    portal_exits = (
        _portal_exits(courses, tunnel_leads) if not linked or crossings else {}
    )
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

    def fit_one(layout, contacts, fork, recipe, adjustment=0.0, *, consumed=None):
        nonlocal blocked
        outline = junction_footprint(layout)
        if _blocks_tunnel(
            outline,
            tunnel_leads,
            contacts,
            fork,
            crossover=consumed is not None,
            surface_joints=surface_joints,
        ):
            return False
        seated = fit_rail_junction_bed(
            layout,
            formations,
            contacts[0].owner,
            consumed or (),
            contacts,
            extent,
            blocked,
            height,
            tunnels,
            overpasses,
            recipe,
            formation_areas=formation_areas,
            domain=outline,
            approach_adjustment_m=adjustment,
        )
        if seated is not None:
            replaced.update(seated)
            blocked = polygonal_area(blocked.union(outline, grid_size=1e-6))
            return True
        return False

    pairs = portal_throats(turnouts, courses, portal_exits)
    tried = set()

    def fit(windows, recipe):
        through = None
        for layout, contacts, fork in windows:
            if (
                not layout.turnouts
                and len(contacts) == 2
                and fork is None
                and through is None
            ):
                through = contacts
            if fit_one(layout, contacts, fork, recipe):
                return True
            if len(contacts) != 3 or not layout.turnouts or fork is not None:
                continue
            switch = layout.turnouts[0]
            pair = pairs.get(switch.members)
            if pair is None or switch.members in tried:
                continue
            tried.add(switch.members)
            first = pair[0]
            if any(
                (design := design_for(axis)) is None or design.track != recipe
                for axis in (first.main, first.branch)
            ):
                continue
            if any(formations[c.owner][0].open_ends for c in contacts):
                continue
            for group, retained, consumed in fit_throat_windows(
                pair, switch, contacts, index, ends, replaced, recipe
            ):
                if fit_one(group, retained, None, recipe, consumed=consumed):
                    fitted.update(t.members for t in group.turnouts)
                    return True
        if through:
            # A free clipped end can absorb a vertical transition too long for the gap.
            anchor, free = sorted(through, key=lambda contact: -contact.tail.length)
            terminal = shapely.Point(free.tail.coords[-1])
            bed = formations[free.owner][0]
            if (
                not bed.open_ends
                and terminal.dwithin(
                    extent.boundary, BALLAST_WIDTH / 2 + STEM_TOLERANCE_M
                )
                and not terminal.dwithin(blocked, BALLAST_WIDTH / 2)
                and not len(tunnel_leads.query(terminal, "dwithin", BALLAST_WIDTH))
            ):
                axis = shapely.LineString(
                    [*anchor.continuation.coords, *free.tail.coords[1:]]
                )
                contact = RailJunctionContact(anchor.owner, axis, anchor.tail)
                fixed_z = formations[anchor.owner][0].heights(
                    np.asarray(anchor.tail.coords[:1])
                )[0]
                free_z = bed.heights(np.asarray(free.tail.coords[:1]))[0]
                return fit_one(
                    TrackLayout((axis,), ()),
                    (contact,),
                    None,
                    recipe,
                    adjustment=abs(fixed_z - free_z),
                    consumed=(free.owner,),
                )
        return False

    if not linked and len(tunnel_leads):
        for layout, contacts, recipe, consumed in portal_crossovers(
            turnouts,
            courses,
            tunnel_leads,
            formations,
            formation_areas,
            replaced,
            design_for,
        ):
            if fit_one(layout, contacts, None, recipe, consumed=consumed):
                fitted.update(t.members for t in layout.turnouts)

    # Try the two platform tracks before a simple through route claims their stem.
    if pairs:
        turnouts = sorted(turnouts, key=lambda turn: turn.members not in pairs)
    for turn in turnouts:
        if turn.members in fitted:
            continue
        arms = [courses[i] for i in turn.members]
        centre = turnout_centre(arms)
        if centre is None:
            continue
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
                windows = (
                    (layout, contacts, None)
                    for layout, contacts in linked_turnout(
                        turn, centre, index, ends, replaced, recipe
                    )
                )
            else:
                approaches = _approach(
                    axis, axis.project(centre), nearby, ends, replaced, recipe
                )
                if approaches is None:
                    continue
                windows = _windows(
                    turn,
                    centre,
                    axis,
                    approaches,
                    index,
                    ends,
                    replaced,
                    formations,
                    design_for,
                    recipe,
                    arms,
                    portal_exits,
                )
            if fit(windows, recipe):
                fitted.add(turn.members)
                break
    for centre, arms in crossings:
        if extent.covers(centre):
            through = _through_route(
                centre, arms, courses, index, ends, replaced, design_for
            )
            if through is not None:
                axis, contacts, recipe = through
                fork = _station_fork(
                    arms, courses, portal_exits, surface_joints, contacts
                )
                fit(_through_windows(axis, contacts, formations, fork), recipe)
    for proposal in inferred:
        if not extent.covers(proposal.joint):
            continue
        for layout, contacts, adjustment in switch_windows(
            proposal, index, ends, formation_areas, formations, replaced
        ):
            if fit_one(layout, contacts, None, proposal.recipe, adjustment):
                break
    for i, pieces in sorted(replaced.items(), reverse=True):
        formations[i : i + 1] = pieces
    return fitted, blocked
