"""Tie a buried carriageway to a surface approach with a bounded grade fit."""

from dataclasses import replace
from math import ceil

import numpy as np
import shapely

from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.lattice import corridor_lattice

from .bridge_passages import PROFILE_SPACING_M
from .buried_rail import MINIMUM_COVER_M
from .buried_road import MAXIMUM_SECTIONS
from .passage_pavement import GroundSections, pavement_ground_overlay
from .road_tunnels import (
    LINING_DEPTH,
    PREFERRED_CLEARANCE,
    fit_floor,
    prepare_tunnel,
    tunnel_surface,
)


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
    if (
        axis.geom_type != "LineString"
        or axis.is_empty
        or not axis.is_simple
        or not np.isfinite(
            [axis.length, width_m, floor_m, maximum_grade, maximum_fill_m]
        ).all()
        or width_m <= 0
        or maximum_grade <= 0
        or maximum_fill_m < 0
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
    distance = PROFILE_SPACING_M
    end = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, [axis.length - distance, axis.length])
    )
    end_grade = float(np.diff(sample(end))[0] / distance)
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
