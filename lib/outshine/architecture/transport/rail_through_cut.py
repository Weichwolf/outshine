"""Fit a rail cutting and its two bores as a single track profile."""

from dataclasses import dataclass, replace
from itertools import chain, pairwise

import numpy as np
import shapely

from outshine.geometry.route_sections import PROFILE_SPACING_M
from outshine.terrain.ground_surface import clip_route_areas, terrain_triangles
from outshine.terrain.lattice import corridor_lattice

from .passage_pavement import GroundSections
from .rail_cutting_sites import RailCuttingFloor
from .rail_hardware import RailBudget
from .rail_parameters import (
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    RAIL_BORE_CLEARANCE_M,
    RAIL_BORE_WIDTH_M,
)
from .rail_tunnel_floor import overhead_floor_limits
from .rail_tunnels import AREA_TOLERANCE_M2, RailTie, RailTunnel, _track_hardware
from .road_tunnels import LINING_DEPTH, fit_floor, prepare_tunnel, tunnel_surface

CONTACT_TOLERANCE_M = 2e-6
MAXIMUM_PROFILE_STATIONS = RailBudget().maximum_stations


@dataclass(frozen=True, slots=True)
class RailBoreTie:
    elevation: float
    section: shapely.LineString
    grade: float = 0.0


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
    a, b = (tie.approach if isinstance(tie, RailTie) else None for tie in ties)
    pieces = tuple(
        piece
        for piece in (shapely.reverse(a), shapely.reverse(left), cut, right, b)
        if piece is not None
    )
    if any(first.coords[-1] != second.coords[0] for first, second in pairwise(pieces)):
        return None
    course = shapely.LineString(
        [pieces[0].coords[0], *(point for line in pieces for point in line.coords[1:])]
    )
    if not course.is_simple:
        return None
    limits = np.cumsum(
        [0 if a is None else a.length, left.length, cut.length, right.length]
    )
    return course, ((limits[0], limits[1]), (limits[2], limits[3]))


def fit_through_rail_cut(
    site,
    bores,
    ties,
    extent,
    protected,
    occupied,
    outside_height,
    design,
    *,
    overhead=(),
):
    cut = site.axis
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
    buried_start, buried_end = (isinstance(tie, RailBoreTie) for tie in ties)
    if (not buried_start and start < width / 2) or (
        not buried_end and course.length - stop < width / 2
    ):
        return None
    stations = [] if buried_start else [0, start - width / 2]
    widths = [] if buried_start else [BALLAST_WIDTH, BALLAST_WIDTH]
    stations.extend((start, stop))
    widths.extend((width, width))
    if not buried_end:
        stations.extend((stop + width / 2, course.length))
        widths.extend((BALLAST_WIDTH, BALLAST_WIDTH))
    shoulders = stations, widths
    upper_cuts = shapely.union_all([item.cutting_floor.footprint for item in overhead])
    section = prepare_tunnel(
        course,
        width,
        (start, stop),
        domain.envelope,
        protected.union(upper_cuts),
        occupied,
        shapely.STRtree(shapely.polygons(ground[faces, :2])),
        GroundSections(ground, quads, height, ()),
        height,
        (ground, faces),
        rail_floor=True,
        width_profile=shoulders,
        covered_intervals=intervals,
        buried_start=buried_start,
        buried_end=buried_end,
    )
    if section is None:
        return None
    in_cut = (section.station[:-1] >= intervals[0][1] - 1e-7) & (
        section.station[1:] <= intervals[1][0] + 1e-7
    )
    if (
        shapely.union_all(section.cells[~in_cut]).intersection(upper_cuts).area
        > AREA_TOLERANCE_M2
    ):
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
    between_bores = in_cut[panels] & ~section.required[panels]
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
        floor_maxima=chain(
            maximum,
            *(
                overhead_floor_limits(
                    section.pavement,
                    item.bore.points.reshape(-1, 3),
                    item.bore.faces,
                    RAIL_BORE_CLEARANCE_M + LINING_DEPTH,
                )
                for item in overhead
                if section.footprint.intersects(item.cutting_floor.footprint)
            ),
        ),
    )
    if fit is None:
        return None
    bore = tunnel_surface(section, *fit[:2], preserve_openings=True)
    if bore is None or (hardware := _track_hardware(bore, design.track)) is None:
        return None
    cover = shapely.union_all(section.cells[section.required], grid_size=1e-6)
    open_cut = shapely.union_all(
        section.cells[in_cut & ~section.required], grid_size=1e-6
    )
    return RailTunnel(
        replace(
            bore,
            footprint=clip_route_areas((bore.footprint,), extent),
            openings=clip_route_areas((bore.openings,), extent),
            buried_start=buried_start,
            buried_end=buried_end,
        ),
        hardware,
        frozenset(
            tie.formation
            for tie in ties
            if isinstance(tie, RailTie)
            and tie.formation is not None
            and tie.section is None
        ),
        tuple(
            (tie.formation, tie.section)
            for tie in ties
            if isinstance(tie, RailTie)
            and tie.formation is not None
            and tie.section is not None
        ),
        extent.bounds,
        cover,
        cutting_floor=RailCuttingFloor(site, open_cut),
        gauge_m=design.track.gauge_m,
    )
