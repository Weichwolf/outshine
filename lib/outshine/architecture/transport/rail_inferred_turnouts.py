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
    STEM_TOLERANCE_M,
    TrackLayout,
    Turnout,
    join_track_axes,
    round_exit_bends,
)


@dataclass(frozen=True, slots=True)
class InferredTurnout:
    joint: shapely.Point
    members: tuple[int, int]
    stock: shapely.LineString
    arm: shapely.LineString
    recipe: RailRecipe


def inferred_turnouts(courses, ends, design_for):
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
        back = shapely.LineString([p, p + (p - q) * BALLAST_WIDTH * 2 / span])
        joint = stock.intersection(back)
        if (
            joint.geom_type != "Point"
            or joint.is_empty
            or stock.boundary.dwithin(joint, BALLAST_WIDTH)
        ):
            continue
        yield InferredTurnout(
            joint, (int(j), i), stock, shapely.LineString([joint, q]), design.track
        )


def _branch_end(arm, index, ends, replaced, recipe):
    matches = []
    for k in index.query(arm, "dwithin", STEM_TOLERANCE_M):
        j, line, bed = ends[k]
        if j in replaced or bed.gauge_m != recipe.gauge_m or bed.open_ends:
            continue
        a, b = np.asarray(line.coords[:2])
        if (
            arm.dwithin(shapely.Point(b), STEM_TOLERANCE_M)
            and (b - a) @ np.subtract(arm.coords[-1], arm.coords[0]) > 0
        ):
            matches.append((j, line, bed))
    return matches[0] if len(matches) == 1 else None


def switch_windows(proposal, index, ends, areas, formations, replaced):
    joint, recipe = proposal.joint, proposal.recipe
    branch = _branch_end(proposal.arm, index, ends, replaced, recipe)
    if branch is None:
        return
    j, leg, bed = branch
    owners = [i for i in areas.query(joint, "intersects") if i != j]
    if len(owners) != 1 or owners[0] in replaced:
        return
    i = owners[0]
    main = formations[i][0]
    if (
        main.running_axes
        or main.deck_hardware
        or main.open_ends
        or main.gauge_m != recipe.gauge_m
    ):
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
    lead = 4 * SPACING_M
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
        joined = join_track_axes(
            stem, np.asarray([stem[0], *path.coords]), ALIGNMENT_ALLOWANCE_M
        )
        if joined is None:
            return
        exit_axis = round_exit_bends(joined[0], BALLAST_WIDTH)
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
