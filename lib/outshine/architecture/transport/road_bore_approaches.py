"""Fit retained road approaches between fixed driveable contacts."""

from dataclasses import replace
from math import ceil

import numpy as np
import shapely

from outshine.geometry.route_sections import PROFILE_SPACING_M
from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.lattice import corridor_lattice

from .buried_rail import MINIMUM_COVER_M
from .passage_pavement import GroundSections, pavement_ground_overlay
from .road_connection import MAXIMUM_SECTIONS
from .road_tunnels import (
    LINING_DEPTH,
    PREFERRED_CLEARANCE,
    TerrainTunnel,
    fit_floor,
    prepare_tunnel,
    tunnel_surface,
)


def _approach_ground(axis, width_m, height):
    if (
        axis.geom_type != "LineString"
        or axis.is_empty
        or not axis.is_simple
        or not np.isfinite([axis.length, width_m]).all()
        or width_m <= 0
        or axis.length < 2 * PROFILE_SPACING_M
        or ceil(axis.length / PROFILE_SPACING_M) + len(axis.coords) > MAXIMUM_SECTIONS
    ):
        return None
    domain = axis.buffer(width_m, cap_style="square", join_style="mitre")
    origin = np.asarray(axis.coords[0])
    step = max(PROFILE_SPACING_M, width_m / 2)
    lower, upper = (np.asarray(domain.bounds).reshape(2, 2) - origin[None, :]) / step
    abscissas = [
        anchor + step * np.arange(lo, hi + 1)
        for anchor, lo, hi in zip(
            origin, np.floor(lower).astype(int), np.ceil(upper).astype(int), strict=True
        )
    ]
    vertices, quads, sample = corridor_lattice(*abscissas, domain, height)
    if not np.isfinite(vertices).all():
        return None
    faces = terrain_triangles(quads)
    return domain, vertices, quads, faces, sample


def _contact_grades(axis, height):
    step = PROFILE_SPACING_M
    samples = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, [0, step, axis.length - step, axis.length])
    )
    z = height(samples)
    return (z[[1, 3]] - z[[0, 2]]) / step


def fit_road_bore_approach(
    axis,
    width_m,
    floor_m,
    maximum_grade,
    maximum_fill_m,
    height,
    *,
    foundations,
    crossings,
    water,
):
    if not np.isfinite([floor_m, maximum_grade, maximum_fill_m]).all() or (
        maximum_grade <= 0 or maximum_fill_m < 0
    ):
        return None
    ground = _approach_ground(axis, width_m, height)
    if ground is None:
        return None
    domain, vertices, quads, faces, sample = ground
    cover = shapely.union_all([crossings, *(f.footprint for f in foundations)])
    section = prepare_tunnel(
        axis,
        width_m,
        (0, axis.length),
        domain.envelope,
        cover,
        water,
        shapely.STRtree(shapely.polygons(vertices[faces, :2])),
        GroundSections(vertices, quads, sample, ()),
        sample,
        (vertices, faces),
        start_height=lambda xy: np.full(len(xy), floor_m),
        buried_start=True,
        allow_open=True,
    )
    if section is None:
        return None
    _, end_grade = _contact_grades(axis, sample)
    clearance = PREFERRED_CLEARANCE
    ground = section.overlap
    limits = [(ground.sections, ground.road_weights, ground.height + maximum_fill_m)]
    if foundations:
        pavement = section.pavement
        roads, owners, _, weights = pavement_ground_overlay(
            pavement,
            shapely.STRtree([f.footprint for f in foundations]),
        )
        soles = np.asarray([f.sole_m for f in foundations])[owners]
        offset = (pavement.offsets[roads] * weights).sum(axis=1)
        roof_limit = soles - clearance - LINING_DEPTH - MINIMUM_COVER_M - offset
        limits.append((pavement.sections[roads], weights, roof_limit))
    maxima = (row for values in limits for row in zip(*values, strict=True))
    solution = fit_floor(
        section,
        (0.0, end_grade),
        (vertices, faces),
        None,
        (clearance, clearance),
        grade=maximum_grade,
        floor_maxima=maxima,
    )
    if solution is None or (bore := tunnel_surface(section, *solution[:2])) is None:
        return None
    if bore.cover[0][0] != 0 or bore.openings.is_empty:
        return None
    return replace(bore, buried_start=True)


def fit_open_road_approach(axis, width_m, grade, maximum_fill_m, height, occupied):
    if (
        not np.isfinite([grade, maximum_fill_m]).all()
        or grade <= 0
        or maximum_fill_m < 0
    ):
        return None
    ground = _approach_ground(axis, width_m, height)
    if ground is None:
        return None
    domain, vertices, quads, faces, sample = ground
    section = prepare_tunnel(
        axis,
        width_m,
        (0, axis.length),
        domain.envelope,
        shapely.Polygon(),
        occupied,
        shapely.STRtree(shapely.polygons(vertices[faces, :2])),
        GroundSections(vertices, quads, sample, ()),
        sample,
        (vertices, faces),
        allow_open=True,
    )
    if section is None:
        return None
    overlay = section.overlap
    result = fit_floor(
        section,
        _contact_grades(axis, sample),
        (vertices, faces),
        None,
        (0.0, 0.0),
        grade=grade,
        floor_maxima=zip(
            overlay.sections,
            overlay.road_weights,
            overlay.height + maximum_fill_m,
            strict=True,
        ),
    )
    if result is None:
        return None
    elevation, _, _ = result
    road = section.pavement
    points = np.c_[road.points, elevation[road.sections] + road.offsets]
    return TerrainTunnel(
        section.footprint,
        section.footprint,
        points.reshape(len(section.station), -1, 3),
        road.triangles,
        None,
        0.0,
    )
