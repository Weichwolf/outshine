"""Seat an evidenced diamond within an existing ordinary rail formation."""

from dataclasses import replace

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


def _seat_axes(stock, crossing, recipe):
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
    if reach is None:
        return None
    branch = substring(crossing, *reach)
    limits = _overlap_range(stock, _ballast_area((branch,)), recipe.sleeper_spacing_m)
    if limits is None:
        return None
    return (substring(stock, *limits), branch), limits


def _anchor(axis, surface):
    centre, inward = np.asarray(axis.coords[:2])
    tangent = inward - centre
    normal = tangent[::-1] * [-1, 1] / np.linalg.norm(tangent)
    section = shapely.LineString(centre + np.outer([-0.5, 0.5], normal * BALLAST_WIDTH))
    return RailBallastAnchor(axis, section, surface)


def _seat(diamond, retained, others, extent, terrain, tunnels, overpasses, design_for):
    stock, products = retained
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
    cropped = _seat_axes(centreline, crossing, recipe)
    if cropped is None:
        return None
    axes, (first, last) = cropped
    domain = _ballast_area(axes)
    if domain.geom_type != "Polygon" or not extent.covers(domain):
        return None
    layout = TrackLayout((), (), (replace(diamond, axes=axes),))
    hardware = plan_switch_hardware(layout, axes, domain, recipe)
    if hardware is None:
        return None
    outline = domain.difference(others, grid_size=1e-6)
    seats = track_strips(axes, 0, 2 * rail_foot_reach(recipe.gauge_m))
    bearing = shapely.union_all([hardware.sleepers, *seats])
    if outline.geom_type != "Polygon" or not outline.buffer(
        RAIL_CONTACT_TOLERANCE_M
    ).covers(bearing):
        return None
    axis = axes[0]
    anchors = (_anchor(axis, stock.surface), _anchor(axis.reverse(), stock.surface))
    tails = (
        retain_rail_tail(stock, products, substring(centreline, first, 0), anchors[0]),
        retain_rail_tail(
            stock, products, substring(centreline, last, centreline.length), anchors[1]
        ),
    )
    if any(
        tail is None or tail[0].footprint.intersection(outline).area > 1e-6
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
        anchors=anchors,
        recipe=recipe,
    )
    return None if bed is None else (*tails, bed.product())


def seat_ground_diamonds(
    formations, diamonds, extent, height, blocked, tunnels, overpasses, design_for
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
        occupied = shapely.union_all(
            [
                blocked,
                *(f.footprint for i, (f, _) in enumerate(formations) if i != index),
            ]
        )
        seated = _seat(
            diamond,
            formations[index],
            occupied,
            extent,
            height,
            tunnels,
            overpasses,
            design_for,
        )
        if seated is not None:
            formations[index : index + 1] = seated
