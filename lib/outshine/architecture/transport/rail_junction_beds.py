"""Fit the ballast and preserve the rails beyond each junction contact."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.polygons import polygonal_area

from .rail_approaches import RAIL_CONTACT_TOLERANCE_M
from .rail_ballast import RailBallastAnchor
from .rail_diamond_geometry import ballast_area
from .rail_formation_contacts import retain_rail_tail
from .rail_hardware import rail_foot_reach
from .rail_parameters import BALLAST_WIDTH
from .rail_switch_hardware import plan_switch_hardware
from .shared_rail import fit_rail_bed
from .tram_rails import track_strips


@dataclass(frozen=True, slots=True)
class RailJunctionContact:
    owner: int
    continuation: shapely.LineString
    tail: shapely.LineString


def _anchor(axis, surface, rim=None, recipe=None):
    centre, inward = np.asarray(axis.coords[:2])
    tangent = inward - centre
    normal = tangent[::-1] * [-1, 1] / np.linalg.norm(tangent)
    section = shapely.LineString(centre + np.outer([-0.5, 0.5], normal * BALLAST_WIDTH))
    if rim is not None and not rim.covers(section):
        missing = section.difference(rim)
        half = shapely.Point(centre).distance(missing) - RAIL_CONTACT_TOLERANCE_M
        if half < recipe.sleeper_length_m / 2:
            return None
        section = shapely.LineString(centre + np.outer([-half, half], normal))
    return RailBallastAnchor(axis, section, surface)


def junction_footprint(layout):
    domain = ballast_area(layout.axes)
    if domain.geom_type == "MultiPolygon" and layout.ordinary and layout.turnouts:
        # Buffer consecutive rails together so rounded end caps cannot split a bed.
        paths = shapely.line_merge(shapely.MultiLineString(layout.axes), directed=True)
        domain = ballast_area(shapely.get_parts(paths))
    return domain


def fit_rail_junction_bed(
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
    *,
    formation_areas=None,
    domain=None,
    approach_adjustment_m=0.0,
):
    axes = layout.axes
    if domain is None:
        domain = junction_footprint(layout)
    if domain.geom_type == "MultiPolygon" and len(domain.geoms) == 1:
        domain = domain.geoms[0]
    if domain.geom_type != "Polygon" or not extent.covers(domain):
        return None
    hardware = plan_switch_hardware(layout, axes, domain, recipe)
    if hardware is None:
        return None
    claimed = set(consumed).union(contact.owner for contact in contacts)
    nearby = (
        range(len(formations))
        if formation_areas is None
        else formation_areas.query(domain, "intersects")
    )
    others = shapely.union_all(
        [
            polygonal_area(blocked),
            *(formations[i][0].footprint for i in nearby if i not in claimed),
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
    rim = outline.boundary.buffer(RAIL_CONTACT_TOLERANCE_M)
    for contact in contacts:
        formation, products = formations[contact.owner]
        anchor = _anchor(
            contact.continuation,
            formation.surface,
            rim,
            recipe,
        )
        if anchor is None:
            return None
        tail = retain_rail_tail(formation, products, contact.tail, anchor)
        if (
            tail is None
            or tail[0]
            .footprint.intersection(outline)
            .difference(anchor.section.buffer(RAIL_CONTACT_TOLERANCE_M))
            .area
            > 1e-6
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
        approach_adjustment_m=approach_adjustment_m,
        recipe=recipe,
    )
    if bed is None:
        return None
    replacements[owner].append(bed.product())
    return replacements
