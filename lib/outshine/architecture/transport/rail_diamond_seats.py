"""Seat an evidenced diamond within an existing ordinary rail formation."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from .bridge_passages import PROFILE_SPACING_M
from .rail_approaches import RAIL_CONTACT_TOLERANCE_M
from .rail_ballast import RailBallastAnchor
from .rail_formation_contacts import retain_rail_tail
from .rail_hardware import rail_foot_reach
from .rail_parameters import BALLAST_WIDTH
from .rail_switch_hardware import plan_switch_hardware
from .rail_turnouts import TURN_CHORD_ERROR_M, TrackLayout
from .shared_rail import fit_rail_bed
from .tram_rails import FLANGEWAY_WIDTH_M, RAIL_HEAD_WIDTH_M, track_strips


def _stock_axis(diamond, stock, pivot):
    at = stock.project(pivot)
    probe = substring(stock, max(0, at - PROFILE_SPACING_M), at + PROFILE_SPACING_M)
    matches = [
        axis for axis in diamond.axes if axis.buffer(TURN_CHORD_ERROR_M).covers(probe)
    ]
    if len(matches) != 1:
        return None
    return next(axis for axis in diamond.axes if axis is not matches[0])


def _overlap_range(axis, area, margin):
    stations = shapely.line_locate_point(
        axis, shapely.points(shapely.get_coordinates(area))
    )
    if not len(stations):
        return None
    start, stop = stations.min() - margin, stations.max() + margin
    return (start, stop) if 0 < start < stop < axis.length else None


def _ballast_area(axes):
    return shapely.union_all(
        shapely.buffer(axes, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"),
        grid_size=1e-6,
    )


def _crossing_span(stock, crossing, recipe):
    axes = (stock, crossing)
    heads = (recipe.gauge_m + RAIL_HEAD_WIDTH_M) / 2
    flange = (recipe.gauge_m - FLANGEWAY_WIDTH_M) / 2
    # Include both running rails and the full flangeway through each frog.
    tread = [
        shapely.union_all(track_strips((axis,), heads, RAIL_HEAD_WIDTH_M))
        for axis in axes
    ]
    channels = [
        shapely.union_all(track_strips((axis,), flange, FLANGEWAY_WIDTH_M))
        for axis in axes
    ]
    grooves = (
        tread[0].intersection(channels[1]).union(tread[1].intersection(channels[0]))
    )
    reach = _overlap_range(crossing, grooves, recipe.sleeper_width_m / 2)
    return None if reach is None else substring(crossing, *reach)


def _anchor(axis, surface):
    centre, inward = np.asarray(axis.coords[:2])
    tangent = inward - centre
    normal = tangent[::-1] * [-1, 1] / np.linalg.norm(tangent)
    section = shapely.LineString(centre + np.outer([-0.5, 0.5], normal * BALLAST_WIDTH))
    return RailBallastAnchor(axis, section, surface)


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
    limits = _overlap_range(
        centreline, _ballast_area((branch,)), recipe.sleeper_spacing_m
    )
    if limits is None:
        return None
    first, last = limits
    axes = substring(centreline, first, last), branch
    domain = _ballast_area(axes)
    if domain.geom_type != "Polygon" or not extent.covers(domain):
        return None
    layout = TrackLayout((), (), (replace(diamond, axes=axes),))
    hardware = plan_switch_hardware(layout, axes, domain, recipe)
    if hardware is None:
        return None
    claimed = {owner, *(approach.index for approach in approaches)}
    others = shapely.union_all(
        [
            blocked,
            *(f.footprint for i, (f, _) in enumerate(formations) if i not in claimed),
        ]
    )
    outline = domain.difference(others, grid_size=1e-6)
    seats = track_strips(axes, 0, 2 * rail_foot_reach(recipe.gauge_m))
    bearing = shapely.union_all([hardware.sleepers, *seats])
    if outline.geom_type != "Polygon" or not outline.buffer(
        RAIL_CONTACT_TOLERANCE_M
    ).covers(bearing):
        return None
    stock, products = formations[owner]
    axis = axes[0]
    anchors = [_anchor(axis, stock.surface), _anchor(axis.reverse(), stock.surface)]
    tails = (
        retain_rail_tail(stock, products, substring(centreline, first, 0), anchors[0]),
        retain_rail_tail(
            stock, products, substring(centreline, last, centreline.length), anchors[1]
        ),
    )
    replacements = {owner: tails}
    for approach in approaches:
        formation, approach_products = formations[approach.index]
        anchor = _anchor(
            branch.reverse() if approach.reverse else branch, formation.surface
        )
        anchors.append(anchor)
        replacements[approach.index] = (
            retain_rail_tail(formation, approach_products, approach.tail, anchor),
        )
    if any(
        tail is None
        or tail[0].footprint.intersection(outline, grid_size=1e-6).area > 1e-6
        for tails in replacements.values()
        for tail in tails
    ):
        return None
    bed = fit_rail_bed(
        outline,
        layout,
        axes,
        terrain,
        tuple(
            t for t in tunnels if outline.intersects(t.footprint.difference(t.openings))
        ),
        tuple(d for d in overpasses if outline.intersects(d.footprint)),
        anchors=tuple(anchors),
        recipe=recipe,
    )
    if bed is None:
        return None
    replacements[owner] = (*replacements[owner], bed.product())
    return replacements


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
    branch = _crossing_span(centreline, crossing, recipe)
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
