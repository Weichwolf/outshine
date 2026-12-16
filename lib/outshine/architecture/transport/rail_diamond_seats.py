"""Seat an evidenced diamond within an existing ordinary rail formation."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.route_sections import PROFILE_SPACING_M

from .rail_diamond_geometry import axis_range, ballast_area, crossing_span
from .rail_junction_beds import (
    RailJunctionContact,
    fit_rail_junction_bed,
)
from .rail_parameters import RAIL_CONTACT_TOLERANCE_M
from .rail_turnouts import TURN_CHORD_ERROR_M, TrackLayout


def _stock_axis(diamond, stock, pivot):
    at = stock.project(pivot)
    probe = substring(stock, max(0, at - PROFILE_SPACING_M), at + PROFILE_SPACING_M)
    matches = [
        axis for axis in diamond.axes if axis.buffer(TURN_CHORD_ERROR_M).covers(probe)
    ]
    if len(matches) != 1:
        return None
    return next(axis for axis in diamond.axes if axis is not matches[0])


@dataclass(frozen=True, slots=True)
class _Approach:
    index: int
    prefix: shapely.LineString
    tail: shapely.LineString
    reverse: bool


def _approach(branch, pivot, reverse, members, formations, owner, recipe, design_for):
    inward = branch.reverse() if reverse else branch
    room = min(PROFILE_SPACING_M, inward.project(pivot) / 2)
    probe = substring(inward, 0, room)
    matches = [
        axis for axis in members if axis.buffer(TURN_CHORD_ERROR_M).covers(probe)
    ]
    if len(matches) != 1:
        return None
    (axis,) = matches
    if axis.project(shapely.Point(probe.coords[-1])) < axis.project(
        shapely.Point(probe.coords[0])
    ):
        axis = axis.reverse()
    port = shapely.Point(inward.coords[0])
    mouth = axis.project(port)
    corridor = axis.buffer(TURN_CHORD_ERROR_M)
    options = []
    for index, (formation, _) in enumerate(formations):
        if (
            index == owner
            or formation.running_axes
            or formation.deck_hardware
            or formation.gauge_m != recipe.gauge_m
        ):
            continue
        centreline = shapely.LineString(formation.centreline)
        for tail in (centreline, centreline.reverse()):
            start = shapely.Point(tail.coords[0])
            station = axis.project(start)
            if mouth - station <= RAIL_CONTACT_TOLERANCE_M or any(
                seam.dwithin(start, RAIL_CONTACT_TOLERANCE_M)
                for seam in formation.open_ends
            ):
                continue
            run = min(
                np.linalg.norm(np.subtract(*tail.coords[:2])) / 2,
                recipe.sleeper_spacing_m,
            )
            leading = substring(tail, 0, run)
            cut = shapely.Point(leading.coords[-1])
            entry = axis.project(cut)
            if entry >= station or not corridor.covers(leading):
                continue
            section = substring(axis, entry, mouth)
            prefix = shapely.LineString(
                [cut.coords[0], *section.coords[1:-1], port.coords[0]]
            )
            if all(
                (design := design_for(piece)) is not None and design.track == recipe
                for piece in (centreline, prefix)
            ):
                options.append(
                    (
                        station,
                        _Approach(
                            index, prefix, substring(tail, run, tail.length), reverse
                        ),
                    )
                )
    if not options:
        return None
    options.sort(key=lambda option: option[0], reverse=True)
    if len(options) > 1 and options[0][0] - options[1][0] <= TURN_CHORD_ERROR_M:
        return None
    return options[0][1]


def _join_branch(branch, approaches):
    for approach in approaches:
        if approach.reverse:
            branch = shapely.LineString(
                [*branch.coords, *approach.prefix.reverse().coords[1:]]
            )
        else:
            branch = shapely.LineString([*approach.prefix.coords, *branch.coords[1:]])
    return branch


def _fit_seat(
    diamond,
    owner,
    centreline,
    branch,
    approaches,
    formations,
    extent,
    blocked,
    terrain,
    tunnels,
    overpasses,
    recipe,
):
    stations = axis_range(centreline, ballast_area((branch,)))
    first = stations.min() - recipe.sleeper_spacing_m
    last = stations.max() + recipe.sleeper_spacing_m
    if not 0 < first < last < centreline.length:
        return None
    stock = substring(centreline, first, last)
    layout = TrackLayout((), (), (replace(diamond, axes=(stock, branch)),))
    contacts = (
        RailJunctionContact(owner, stock, substring(centreline, first, 0)),
        RailJunctionContact(
            owner, stock.reverse(), substring(centreline, last, centreline.length)
        ),
        *(
            RailJunctionContact(
                approach.index,
                branch.reverse() if approach.reverse else branch,
                approach.tail,
            )
            for approach in approaches
        ),
    )
    return fit_rail_junction_bed(
        layout,
        formations,
        owner,
        (),
        contacts,
        extent,
        blocked,
        terrain,
        tunnels,
        overpasses,
        recipe,
    )


def _seat(
    diamond,
    owner,
    members,
    formations,
    extent,
    height,
    blocked,
    tunnels,
    overpasses,
    design_for,
):
    stock, _ = formations[owner]
    pivot = diamond.axes[0].intersection(diamond.axes[1])
    centreline = shapely.LineString(stock.centreline)
    crossing = _stock_axis(diamond, centreline, pivot)
    if crossing is None:
        return None
    design, cross_design = design_for(centreline), design_for(crossing)
    if design is None or cross_design is None or design.track != cross_design.track:
        return None
    recipe = design.track
    if recipe.gauge_m != stock.gauge_m:
        return None
    branch = crossing_span(centreline, crossing, recipe)
    if branch is None:
        return None
    approaches = tuple(
        approach
        for reverse in (False, True)
        if (
            approach := _approach(
                branch, pivot, reverse, members, formations, owner, recipe, design_for
            )
        )
        is not None
    )
    choices = [(approach,) for approach in approaches]
    if len(approaches) == 2 and approaches[0].index != approaches[1].index:
        choices.insert(0, approaches)
    for plan in (*choices, ()):
        path = _join_branch(branch, plan)
        seated = _fit_seat(
            diamond,
            owner,
            centreline,
            path,
            plan,
            formations,
            extent,
            blocked,
            height,
            tunnels,
            overpasses,
            recipe,
        )
        if seated is not None:
            return seated
    return None


def seat_ground_diamonds(
    formations,
    diamonds,
    extent,
    height,
    blocked,
    tunnels,
    overpasses,
    design_for,
    *,
    courses=(),
):
    for diamond in diamonds:
        pivot = diamond.axes[0].intersection(diamond.axes[1])
        owners = [
            index
            for index, (formation, _) in enumerate(formations)
            if formation.footprint.covers(pivot)
        ]
        if len(owners) != 1:
            continue
        (index,) = owners
        formation, _ = formations[index]
        if formation.running_axes or formation.deck_hardware:
            continue
        members = (
            tuple(courses[i][1] for i in sorted(diamond.members)) if courses else ()
        )
        seated = _seat(
            diamond,
            index,
            members,
            formations,
            extent,
            height,
            blocked,
            tunnels,
            overpasses,
            design_for,
        )
        if seated is not None:
            for i, pieces in sorted(seated.items(), reverse=True):
                formations[i : i + 1] = pieces
