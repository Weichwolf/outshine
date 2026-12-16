"""Fit a bridge rail formation to the retained ground tracks at its exits."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.route_sections import PROFILE_SPACING_M

from .rail_ballast import RailBallastAnchor
from .rail_formation import RailFormation
from .rail_formation_contacts import retain_rail_tail
from .rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    MAXIMUM_RAIL_GRADE,
    RAIL_CONTACT_TOLERANCE_M,
)
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M, TURN_CHORD_ERROR_M
from .shared_rail import fit_rail_bed, retained_bed_ends


@dataclass(frozen=True, slots=True)
class RailForkHandoff:
    formation: RailFormation
    deck_anchor: RailBallastAnchor
    blocked: shapely.Geometry
    extent: shapely.Polygon
    support: shapely.Geometry


@dataclass(frozen=True, slots=True)
class _RailJoin:
    anchor: RailBallastAnchor
    tail: shapely.LineString
    branch: shapely.LineString | None = None
    collar: shapely.Polygon | None = None


def _matching_axis(terminal, retained):
    tolerance = RAIL_CONTACT_TOLERANCE_M
    centre, inside = np.asarray(terminal.continuation.coords[:2])
    outward = centre - inside
    outward /= np.linalg.norm(outward)
    point = shapely.Point(centre)
    if not retained.footprint.dwithin(point, TURN_CHORD_ERROR_M):
        return None
    axis = shapely.LineString(retained.centreline)
    if not axis.is_simple or not axis.dwithin(point, TURN_CHORD_ERROR_M):
        return None
    start = axis.project(point)
    probe = min(PROFILE_SPACING_M, start, axis.length - start)
    if probe <= tolerance:
        return None
    tangent = np.subtract(
        axis.interpolate(start + probe).coords[0],
        axis.interpolate(start - probe).coords[0],
    )
    tangent /= np.linalg.norm(tangent)
    if abs(tangent @ outward) < np.cos(ALIGNMENT_ALLOWANCE_M / (BALLAST_WIDTH / 2)):
        return None
    if tangent @ outward < 0:
        axis = axis.reverse()
        start = axis.length - start
    if not retained.footprint.buffer(TURN_CHORD_ERROR_M).covers(terminal.section):
        return None
    return axis, start


def _longer_layout(layout, branch):
    def extend(axis):
        if axis.coords[0] == branch.coords[0]:
            return extend(axis.reverse()).reverse()
        if axis.coords[-1] != branch.coords[0]:
            return axis
        return shapely.remove_repeated_points(
            shapely.LineString([*axis.coords, *branch.coords[1:]]),
            tolerance=RAIL_CONTACT_TOLERANCE_M,
        )

    return replace(
        layout,
        ordinary=tuple(extend(axis) for axis in layout.ordinary),
        turnouts=tuple(
            replace(switch, main=extend(switch.main), branch=extend(switch.branch))
            for switch in layout.turnouts
        ),
        diamonds=tuple(
            replace(diamond, axes=tuple(extend(axis) for axis in diamond.axes))
            for diamond in layout.diamonds
        ),
    )


def _extension(terminal, axis, start, stop, retained, blocked):
    half = BALLAST_WIDTH / 2
    collar = substring(axis, max(0.0, start - BALLAST_WIDTH), stop).buffer(
        half, cap_style="flat", join_style="mitre"
    )
    if blocked.intersection(collar).area > 1e-6 or not retained.footprint.buffer(
        RAIL_CONTACT_TOLERANCE_M
    ).covers(collar):
        return None
    branch = list(substring(axis, start, stop).coords)
    centre, inner = np.asarray(branch)[[-1, -2]]
    direction = inner - centre
    direction /= np.linalg.norm(direction)
    contact = terminal.continuation.coords[0]
    if len(branch) == 2 and branch[0] != contact:
        branch.insert(1, axis.interpolate((start + stop) / 2).coords[0])
    branch[0] = contact
    section = shapely.LineString(
        centre + np.array([-half, half])[:, None] * direction[::-1] * [-1, 1]
    )
    return _RailJoin(
        anchor=RailBallastAnchor(
            shapely.LineString((centre, inner)), section, retained.surface
        ),
        tail=substring(axis, stop, axis.length),
        branch=shapely.LineString(branch),
        collar=collar,
    )


def _rail_joins(terminal, axis, start, retained, blocked):
    centre, inner = np.asarray(terminal.continuation.coords[:2])
    tail = substring(axis, start, axis.length)
    outward = centre - inner
    forward = np.subtract(tail.coords[1], tail.coords[0])
    outward /= np.linalg.norm(outward)
    forward /= np.linalg.norm(forward)
    exact_contact = (
        shapely.dwithin(shapely.Point(centre), axis, RAIL_CONTACT_TOLERANCE_M)
        and retained.footprint.buffer(RAIL_CONTACT_TOLERANCE_M).covers(terminal.section)
        and np.linalg.norm(outward - forward) * BALLAST_WIDTH
        <= RAIL_CONTACT_TOLERANCE_M
    )
    if exact_contact:
        yield _RailJoin(
            replace(terminal, retained=retained.surface, reference_inward=False),
            tail,
        )
    xy = np.array([centre])
    rise = abs(
        terminal.retained.partition_heights(xy)[0]
        - retained.surface.partition_heights(xy)[0]
    )
    if not np.isfinite(rise):
        return
    minimum = max(BALLAST_WIDTH, rise / MAXIMUM_RAIL_GRADE)
    for run in (minimum, 1.5 * minimum, 2 * minimum):
        stop = start + run
        if stop + PROFILE_SPACING_M >= axis.length:
            break
        option = _extension(terminal, axis, start, stop, retained, blocked)
        if option is not None:
            yield option


def _handoff_options(plan, previous, ends):
    formation = plan.formation
    contacts = []
    for end in ends:
        matches = []
        for retained, products in previous:
            if (
                retained.running_axes
                or retained.deck_hardware
                or retained.gauge_m != formation.gauge_m
            ):
                continue
            axis = _matching_axis(end, retained)
            if axis is not None:
                matches.append((retained, products, *axis))
        if len(matches) > 1:
            return ()
        if matches:
            ((retained, products, axis, start),) = matches
            options = tuple(_rail_joins(end, axis, start, retained, plan.blocked))
            if not options:
                return ()
            contacts.append((retained, products, options))
    return tuple(contacts)


def _retained_tails(contacts, joins, outline):
    kept = []
    occupied = outline
    for (retained, products, _), join in zip(contacts, joins, strict=True):
        tail = retain_rail_tail(retained, products, join.tail, join.anchor)
        if tail is None or tail[0].footprint.intersection(occupied).area > 1e-6:
            return ()
        kept.append(tail)
        occupied = occupied.union(tail[0].footprint, grid_size=1e-6)
    return tuple(kept)


def fit_rail_fork_handoff(
    plan, previous, height, tunnels, overpasses, *, deck, deck_height
):
    formation = plan.formation
    if formation.layout is None:
        return None
    crop = plan.extent.buffer(-BALLAST_WIDTH / 2).boundary
    try:
        ends = retained_bed_ends(formation, (plan.deck_anchor,), crop=crop)
    except ValueError:
        return None
    contacts = _handoff_options(plan, previous, ends)
    if not contacts:
        return None
    origin = np.asarray([plan.deck_anchor.continuation.coords[0]])
    adjustment = abs(
        plan.deck_anchor.retained.partition_heights(origin)[0]
        - height(origin)[0]
        - BALLAST_DEPTH
    )
    if not np.isfinite(adjustment):
        return None
    for step in range(max(len(options) for _, _, options in contacts)):
        joins = tuple(
            options[min(step, len(options) - 1)] for _, _, options in contacts
        )
        outline = shapely.union_all(
            [
                formation.footprint,
                *(join.collar for join in joins if join.collar is not None),
            ],
            grid_size=1e-6,
        )
        if outline.geom_type != "Polygon":
            continue
        layout = formation.layout
        for join in joins:
            if join.branch is not None:
                layout = _longer_layout(layout, join.branch)
        fit = fit_rail_bed(
            outline,
            layout,
            layout.axes,
            height,
            tuple(
                t
                for t in tunnels
                if outline.intersects(t.footprint.difference(t.openings))
            ),
            tuple(d for d in overpasses if outline.intersects(d.footprint)),
            approach_adjustment_m=adjustment,
            anchors=(plan.deck_anchor, *(join.anchor for join in joins)),
            fixed_deck=(deck, lambda xy: deck_height(xy) + BALLAST_DEPTH),
        )
        if fit is not None:
            tails = _retained_tails(contacts, joins, fit.formation.footprint)
            if tails:
                return fit, tails
    return None
