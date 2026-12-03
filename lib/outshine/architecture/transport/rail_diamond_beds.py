"""Fit the ballast and preserve the rails beyond each diamond contact."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from .rail_approaches import RAIL_CONTACT_TOLERANCE_M
from .rail_ballast import RailBallastAnchor
from .rail_formation_contacts import retain_rail_tail
from .rail_hardware import rail_foot_reach
from .rail_parameters import BALLAST_WIDTH
from .rail_switch_hardware import plan_switch_hardware, rail_frogs
from .shared_rail import fit_rail_bed
from .tram_rails import FLANGEWAY_WIDTH_M, RAIL_HEAD_WIDTH_M, track_strips


@dataclass(frozen=True, slots=True)
class DiamondContact:
    owner: int
    continuation: shapely.LineString
    tail: shapely.LineString


def axis_range(axis, area):
    return shapely.line_locate_point(
        axis, shapely.points(shapely.get_coordinates(area))
    )


def ballast_area(axes):
    return shapely.union_all(
        shapely.buffer(axes, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"),
        grid_size=1e-6,
    )


def crossing_span(stock, crossing, recipe):
    axes = (stock, crossing)
    heads = (recipe.gauge_m + RAIL_HEAD_WIDTH_M) / 2
    if rail_frogs(axes, heads) is None:
        return None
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
    stations = axis_range(crossing, grooves)
    if not len(stations):
        return None
    margin = recipe.sleeper_width_m / 2
    start, stop = stations.min() - margin, stations.max() + margin
    return (
        substring(crossing, start, stop) if 0 < start < stop < crossing.length else None
    )


def _anchor(axis, surface):
    centre, inward = np.asarray(axis.coords[:2])
    tangent = inward - centre
    normal = tangent[::-1] * [-1, 1] / np.linalg.norm(tangent)
    section = shapely.LineString(centre + np.outer([-0.5, 0.5], normal * BALLAST_WIDTH))
    return RailBallastAnchor(axis, section, surface)


def fit_diamond_bed(
    layout,
    formations,
    owner,
    consumed,
    contacts,
    extent,
    blocked,
    height,
    tunnels,
    overpasses,
    recipe,
):
    axes = layout.axes
    domain = ballast_area(axes)
    if domain.geom_type != "Polygon" or not extent.covers(domain):
        return None
    hardware = plan_switch_hardware(layout, axes, domain, recipe)
    if hardware is None:
        return None
    claimed = set(consumed).union(contact.owner for contact in contacts)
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
    replacements = {i: [] for i in claimed}
    anchors = []
    for contact in contacts:
        formation, products = formations[contact.owner]
        anchor = _anchor(contact.continuation, formation.surface)
        tail = retain_rail_tail(formation, products, contact.tail, anchor)
        if (
            tail is None
            or tail[0].footprint.intersection(outline, grid_size=1e-6).area > 1e-6
        ):
            return None
        anchors.append(anchor)
        replacements[contact.owner].append(tail)
    bed = fit_rail_bed(
        outline,
        layout,
        axes,
        height,
        tuple(
            t for t in tunnels if outline.intersects(t.footprint.difference(t.openings))
        ),
        tuple(d for d in overpasses if outline.intersects(d.footprint)),
        anchors=tuple(anchors),
        recipe=recipe,
    )
    if bed is None:
        return None
    replacements[owner].append(bed.product())
    return replacements
