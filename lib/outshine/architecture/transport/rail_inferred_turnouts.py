"""Recover a missing switch where a mapped branch stops inside the main gauge."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from .rail_ballast import SPACING_M
from .rail_hardware import RailRecipe
from .rail_junction_beds import RailJunctionContact
from .rail_parameters import BALLAST_WIDTH, MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE
from .rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    MINIMUM_TURN_RADIUS_M,
    STEM_TOLERANCE_M,
    TURN_CHORD_ERROR_M,
    TrackLayout,
    Turnout,
    join_track_axes,
    minimum_switch_stem,
    round_exit_bends,
)


@dataclass(frozen=True, slots=True)
class InferredTurnout:
    joint: shapely.Point
    tip: shapely.Point
    members: tuple[int, int]
    stock: shapely.LineString
    arm: shapely.LineString
    recipe: RailRecipe


def inferred_turnouts(courses, ends, design_for, *, allow_overshoot=False):
    tree = shapely.STRtree([axis for _, axis in courses])
    for node, arms in ends.items():
        if len(arms) != 1 or node.domain[0] != "rail":
            continue
        ((i, side),) = arms
        line = courses[i][1]
        if side:
            line = line.reverse()
        p, q = np.asarray(line.coords[:2])
        tip = shapely.Point(p)
        nearby = [j for j in tree.query(tip, "dwithin", BALLAST_WIDTH / 2) if j != i]
        if len(nearby) != 1:
            continue
        j = nearby[0]
        nodes, stock = courses[j]
        if nodes[0].domain != node.domain or node in nodes:
            continue
        design = design_for(line)
        if (
            design is None
            or design_for(stock) != design
            or stock.distance(tip) > design.track.gauge_m / 2
        ):
            continue
        span = np.linalg.norm(q - p)
        if span <= STEM_TOLERANCE_M:
            continue
        reach = BALLAST_WIDTH * 2
        back = shapely.LineString([p, p + (p - q) * reach / span])
        joint = stock.intersection(back)
        if allow_overshoot and joint.is_empty and span > reach:
            # A simplified branch can continue just beyond the stock centreline.
            joint = stock.intersection(shapely.LineString([p, line.interpolate(reach)]))
        if (
            joint.geom_type != "Point"
            or joint.is_empty
            or stock.boundary.dwithin(joint, BALLAST_WIDTH)
        ):
            continue
        yield InferredTurnout(
            joint, tip, (int(j), i), stock, shapely.LineString([joint, q]), design.track
        )


def reserve_stock_tracks(candidates, proposals, occupied):
    if not proposals:
        return candidates
    tracks = list(candidates)
    index = shapely.STRtree(tracks)
    for proposal in proposals:
        joint = proposal.joint
        if occupied.intersects(joint):
            continue
        at_joint = index.query(joint, "dwithin", STEM_TOLERANCE_M)
        if len(at_joint) != 1:
            continue
        stock = tracks[at_joint[0]]
        if not proposal.stock.buffer(STEM_TOLERANCE_M).covers(stock):
            continue
        tips = index.query(proposal.tip, "dwithin", STEM_TOLERANCE_M)
        branches = [i for i in tips if i != at_joint[0]]
        if len(branches) != 1:
            continue
        j = branches[0]
        line = tracks[j]
        start, end = shapely.points([line.coords[0], line.coords[-1]])
        if not (
            proposal.tip.dwithin(start, STEM_TOLERANCE_M)
            or proposal.tip.dwithin(end, STEM_TOLERANCE_M)
        ):
            continue
        free = line.difference(stock.buffer(BALLAST_WIDTH))
        if free.geom_type == "LineString" and free.length >= BALLAST_WIDTH:
            tracks[j] = free
    return tracks


def _branch_end(arm, areas, formations, replaced, recipe):
    matches = []
    direction = np.subtract(arm.coords[-1], arm.coords[0])
    band = arm.buffer(STEM_TOLERANCE_M)
    for j in areas.query(arm, "dwithin", STEM_TOLERANCE_M):
        bed = formations[j][0]
        if (
            j in replaced
            or bed.gauge_m != recipe.gauge_m
            or bed.open_ends
            or bed.deck_hardware
        ):
            continue
        if bed.running_axes and (
            bed.layout is None or bed.layout.ordinary != bed.running_axes
        ):
            continue
        for axis in bed.running_axes or (shapely.LineString(bed.centreline),):
            for line in (axis, axis.reverse()):
                a, b = np.asarray(line.coords[:2])
                if (b - a) @ direction > 0 and band.covers(shapely.LineString([a, b])):
                    matches.append((j, line, bed))
    return matches[0] if len(matches) == 1 else None


def _departure(proposal, owner, index, ends, replaced, lead):
    """Leave the fitted switch intact and start on its outgoing track."""
    target = shapely.Point(proposal.arm.coords[-1])
    exits = [
        shapely.Point(axis.coords[-1])
        for switch in owner.layout.turnouts
        if proposal.members[0] in switch.members
        for axis in (switch.main, switch.branch)
        if axis.dwithin(proposal.joint, STEM_TOLERANCE_M)
    ]
    matches = []
    for end in exits:
        if not proposal.arm.dwithin(end, BALLAST_WIDTH / 2):
            continue
        for k in index.query(end, "dwithin", STEM_TOLERANCE_M):
            i, track, bed = ends[k]
            if i in replaced or len(bed.open_ends) != 1:
                continue
            if not bed.open_ends[0].dwithin(end, STEM_TOLERANCE_M):
                continue
            # Retain two profile intervals between the two fitted beds.
            pivot = track.interpolate(lead + 2 * SPACING_M)
            if proposal.stock.dwithin(pivot, STEM_TOLERANCE_M) and pivot.distance(
                target
            ) < end.distance(target):
                matches.append((i, bed, pivot))
    return matches[0] if len(matches) == 1 else None


def _smooth_exit(axis):
    # Reject unrounded corners where the tangent arcs did not fit.
    edges = np.diff(np.asarray(axis.coords), axis=0)
    headings = np.arctan2(edges[:, 1], edges[:, 0])
    limit = 2 * np.arccos(1 - TURN_CHORD_ERROR_M / MINIMUM_TURN_RADIUS_M)
    return np.all(np.abs(np.diff(np.unwrap(headings))) <= limit)


def switch_windows(proposal, index, ends, areas, formations, replaced):
    joint, recipe = proposal.joint, proposal.recipe
    branch = _branch_end(proposal.arm, areas, formations, replaced, recipe)
    if branch is None:
        return
    j, leg, bed = branch
    owners = [i for i in areas.query(joint, "intersects") if i != j]
    if len(owners) != 1 or owners[0] in replaced:
        return
    i = owners[0]
    main = formations[i][0]
    lead = 4 * SPACING_M
    if main.gauge_m != recipe.gauge_m or main.deck_hardware:
        return
    shifted = main.layout is not None and bool(main.layout.turnouts)
    if shifted:
        departure = _departure(proposal, main, index, ends, replaced, lead)
        if departure is None:
            return
        i, main, joint = departure
        if i == j or main.gauge_m != recipe.gauge_m:
            return
    elif main.running_axes:
        return
    axis = shapely.LineString(main.centreline)
    if not axis.dwithin(joint, STEM_TOLERANCE_M):
        return
    pivot = axis.project(joint)
    point = shapely.Point(leg.coords[0])
    if axis.project(point) < pivot:
        axis = axis.reverse()
        pivot = axis.length - pivot
    gap = joint.distance(point)
    if gap <= STEM_TOLERANCE_M:
        return
    if main.open_ends:
        if len(main.open_ends) != 1 or not main.open_ends[0].dwithin(
            shapely.Point(axis.coords[0]), STEM_TOLERANCE_M
        ):
            return
        lead = min(lead, pivot - 2 * SPACING_M)
        if lead < minimum_switch_stem(recipe):
            return
    stop = axis.project(point) + lead
    if (
        pivot <= lead + SPACING_M
        or stop >= axis.length - SPACING_M
        or stop <= pivot + lead
    ):
        return
    stock = substring(axis, pivot - lead, stop)
    if not proposal.stock.buffer(STEM_TOLERANCE_M).covers(stock):
        return
    incoming = substring(axis, pivot - lead, 0)
    outgoing = substring(axis, stop, axis.length)
    stem = np.asarray(
        substring(axis, pivot, pivot - lead).simplify(STEM_TOLERANCE_M).coords
    )
    # Bound additional earthwork by the step between the two existing beds.
    opposite = axis.interpolate(axis.project(point))
    elevation = bed.heights(np.asarray(leg.coords[:1]))[0]
    adjustment = abs(main.heights(np.asarray(opposite.coords))[0] - elevation)
    rise = abs(main.heights(np.asarray(joint.coords))[0] - elevation)
    # Reserve one grade transition beyond the steepest possible ramp.
    transition = MAXIMUM_RAIL_GRADE / MAXIMUM_GRADE_CHANGE
    reach = max(lead, rise / MAXIMUM_RAIL_GRADE - gap + transition)
    for cut in (reach, reach + transition):
        if cut + SPACING_M >= leg.length:
            return
        path = substring(leg, 0, cut)
        if shifted:
            path = path.simplify(STEM_TOLERANCE_M)
        joined = join_track_axes(
            stem, np.asarray([stem[0], *path.coords]), ALIGNMENT_ALLOWANCE_M
        )
        if joined is None:
            return
        exit_axis = round_exit_bends(joined[0], BALLAST_WIDTH)
        if shifted and not _smooth_exit(exit_axis):
            continue
        tail = substring(leg, cut, leg.length)
        yield (
            TrackLayout((), (Turnout(proposal.members, stock, exit_axis),)),
            (
                RailJunctionContact(i, stock, incoming),
                RailJunctionContact(i, stock.reverse(), outgoing),
                RailJunctionContact(j, exit_axis.reverse(), tail),
            ),
            adjustment,
        )
