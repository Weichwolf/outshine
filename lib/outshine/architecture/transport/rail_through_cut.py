"""Fit a rail cutting and its two bores as a single track profile."""

from dataclasses import replace
from itertools import pairwise

import numpy as np
import shapely

from outshine.terrain.ground_surface import clip_route_areas, terrain_triangles
from outshine.terrain.lattice import corridor_lattice

from .bridge_passages import PROFILE_SPACING_M
from .passage_pavement import GroundSections
from .rail_hardware import RailBudget
from .rail_parameters import (
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    RAIL_BORE_CLEARANCE_M,
    RAIL_BORE_WIDTH_M,
)
from .rail_tunnels import RailTunnel, _track_hardware
from .road_tunnels import LINING_DEPTH, fit_floor, prepare_tunnel, tunnel_surface

CONTACT_TOLERANCE_M = 2e-6
MAXIMUM_PROFILE_STATIONS = RailBudget().maximum_stations


def rail_profile_terrain(domain, anchor, outside_height):
    anchor = np.asarray(anchor)
    step = RAIL_BORE_WIDTH_M / 2
    low, high = (np.asarray(domain.bounds).reshape(2, 2) - anchor) / step
    east, north = (
        origin + step * np.arange(lo, hi + 1)
        for origin, lo, hi in zip(
            anchor, np.floor(low).astype(int), np.ceil(high).astype(int), strict=True
        )
    )
    return corridor_lattice(east, north, domain, outside_height)


def _layout(cut, bores, ties):
    left, right = bores
    a, b = (tie.approach for tie in ties)
    pieces = (shapely.reverse(a), shapely.reverse(left), cut, right, b)
    if any(first.coords[-1] != second.coords[0] for first, second in pairwise(pieces)):
        return None
    course = shapely.LineString(
        [pieces[0].coords[0], *(point for line in pieces for point in line.coords[1:])]
    )
    if not course.is_simple:
        return None
    limits = np.cumsum([part.length for part in pieces])
    return course, ((limits[0], limits[1]), (limits[2], limits[3]))


def fit_through_rail_cut(
    cut,
    bores,
    ties,
    extent,
    protected,
    occupied,
    outside_height,
    design,
):
    layout = _layout(cut, bores, ties)
    if layout is None:
        return None
    course, intervals = layout
    if (
        course.length / PROFILE_SPACING_M + len(course.coords)
        > MAXIMUM_PROFILE_STATIONS
    ):
        return None
    width = RAIL_BORE_WIDTH_M
    domain = course.buffer(width, cap_style="square", join_style="mitre")
    if not domain.intersects(extent):
        return None
    ground, quads, height = rail_profile_terrain(domain, cut.coords[0], outside_height)
    if not np.isfinite(ground).all():
        return None
    faces = terrain_triangles(quads)
    (start, _), (_, stop) = intervals
    if min(start, course.length - stop) < width / 2:
        return None
    shoulders = (
        [0, start - width / 2, start, stop, stop + width / 2, course.length],
        [BALLAST_WIDTH, BALLAST_WIDTH, width, width, BALLAST_WIDTH, BALLAST_WIDTH],
    )
    section = prepare_tunnel(
        course,
        width,
        (start, stop),
        domain.envelope,
        protected,
        occupied,
        shapely.STRtree(shapely.polygons(ground[faces, :2])),
        GroundSections(ground, quads, height, ()),
        height,
        (ground, faces),
        rail_floor=True,
        width_profile=shoulders,
        covered_intervals=intervals,
    )
    if section is None:
        return None
    full_width = np.interp(section.station, *shoulders) >= width - CONTACT_TOLERANCE_M
    if not (full_width[:-1] & full_width[1:])[section.required].all():
        return None
    ends = section.sections[[0, -1]]
    if any(
        tie.section is not None
        and tie.section.hausdorff_distance(shapely.LineString(end))
        > CONTACT_TOLERANCE_M
        for tie, end in zip(ties, ends, strict=True)
    ):
        return None
    prior = section.pavement.prior.copy()
    under_cover = np.r_[section.required, False] | np.r_[False, section.required]
    prior[under_cover] -= RAIL_BORE_CLEARANCE_M + LINING_DEPTH
    prior[[0, -1]] = ties[0].elevation, ties[1].elevation
    section = replace(section, pavement=replace(section.pavement, prior=prior))
    cover = section.overlap
    panels = cover.sections.min(axis=1)
    between_bores = (
        (section.station[panels] >= intervals[0][1] - 1e-7)
        & (section.station[panels + 1] <= intervals[1][0] + 1e-7)
        & ~section.required[panels]
    )
    if not between_bores.any():
        return None
    maximum = zip(
        cover.sections[between_bores],
        cover.road_weights[between_bores],
        cover.height[between_bores],
        strict=True,
    )
    fit = fit_floor(
        section,
        (-ties[0].grade, ties[1].grade),
        (ground, faces),
        None,
        (RAIL_BORE_CLEARANCE_M, RAIL_BORE_CLEARANCE_M),
        grade=design.maximum_bore_grade,
        grade_change=MAXIMUM_GRADE_CHANGE,
        floor_maxima=maximum,
    )
    if fit is None:
        return None
    bore = tunnel_surface(section, *fit[:2], preserve_openings=True)
    if bore is None or (hardware := _track_hardware(bore, design.track)) is None:
        return None
    cover = shapely.union_all(section.cells[section.required], grid_size=1e-6)
    return RailTunnel(
        replace(
            bore,
            footprint=clip_route_areas((bore.footprint,), extent),
            openings=clip_route_areas((bore.openings,), extent),
        ),
        hardware,
        frozenset(
            tie.formation
            for tie in ties
            if tie.formation is not None and tie.section is None
        ),
        tuple(
            (tie.formation, tie.section)
            for tie in ties
            if tie.formation is not None and tie.section is not None
        ),
        extent.bounds,
        cover,
    )
