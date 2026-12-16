"""Seat light rail in pedestrian paving connected to a ballasted approach."""

from dataclasses import dataclass

import numpy as np
import shapely
from scipy.optimize import linprog
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import boundary_edges, vertical_faces
from outshine.geometry.route_sections import profile_triangles, route_sections
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import partition_triangles

from .bridge_approach import earthwork_meshes
from .rail_approaches import _grade_for_section, _light_rail_curve
from .rail_formation import RailFormation
from .rail_hardware import RAIL_SECTION_HEIGHT
from .rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    TRAM_GRADE_LIMIT,
)
from .rail_profiles import ballast_profile
from .rail_tunnels import _deck_aligned_approach
from .tram_rails import (
    FLANGEWAY_DEPTH_M,
    FLANGEWAY_WIDTH_M,
    RAIL_HEAD_RISE_M,
    track_strips,
)


@dataclass(frozen=True, slots=True)
class RailPlaza:
    pavement: RailFormation
    trackbed: np.ndarray
    flangeways: shapely.Geometry


def fit_rail_plaza(line, run, xyz, plazas, blocked, height, recipe, reach):
    half = BALLAST_WIDTH / 2
    available = plazas.difference(blocked.buffer(half))
    point = xyz[-1, :, :2].mean(axis=0)
    tail = substring(line, run, min(line.length, run + reach))
    if tail.geom_type != "LineString":
        return None
    start = shapely.Point(tail.coords[0])
    if not available.covers(start):
        return None
    connected = [
        part
        for part in shapely.get_parts(tail.intersection(available))
        if part.geom_type == "LineString" and part.dwithin(start, 1e-6)
    ]
    if len(connected) != 1:
        return None
    (tail,) = connected
    if shapely.Point(tail.coords[-1]).dwithin(start, 1e-6):
        tail = shapely.reverse(tail)
    tangent = point - xyz[-2, :, :2].mean(axis=0)
    distance = np.linalg.norm(tangent)
    tangent /= distance
    course = _light_rail_curve(
        shapely.LineString([point, *tail.coords[1:]]), BALLAST_WIDTH
    )
    if course is None:
        return None
    course = _deck_aligned_approach(shapely.reverse(course), -tangent)
    if course is None:
        return None
    course = shapely.reverse(course)
    first_panel = shapely.LineString(course.coords[:2]).length
    aligned = min(first_panel, recipe.sleeper_width_m)
    layout = route_sections(
        course, BALLAST_WIDTH, keep_knots=False, fixed_stations=(aligned,)
    )
    if layout is None:
        return None
    station, sections, _, _ = layout
    sections[0] = xyz[-1, :, :2]
    centre = sections.mean(axis=1)
    axis = shapely.LineString(centre)
    if not axis.is_simple or not plazas.buffer(1e-6).covers(axis):
        return None
    cells = shapely.polygons(
        np.concatenate((sections[:-1], sections[1:, ::-1]), axis=1)
    )
    footprint = shapely.union_all(cells)
    if (
        footprint.geom_type != "Polygon"
        or not plazas.buffer(half + 1e-6).covers(footprint)
        or footprint.intersection(blocked).area > 1e-6
    ):
        return None
    rail_rise = recipe.sleeper_height_m + RAIL_SECTION_HEIGHT - RAIL_HEAD_RISE_M
    transition = np.sqrt(6 * (BALLAST_DEPTH + rail_rise) / MAXIMUM_GRADE_CHANGE)
    if station[-1] <= transition:
        return None
    phase = np.minimum(station / transition, 1)
    burial = phase**2 * (3 - 2 * phase)
    ground = height(centre)
    if not np.isfinite(ground).all():
        return None
    prior = ground + BALLAST_DEPTH - (BALLAST_DEPTH + rail_rise) * burial
    grade = _grade_for_section(station, sections, TRAM_GRADE_LIMIT)
    bed = ballast_profile(
        station, sections, prior, np.full_like(station, -np.inf), maximum_grade=grade
    )
    slope = (xyz[-1, :, 2] - xyz[-2, :, 2]).mean() / distance
    fit = linprog(
        bed.cost,
        A_ub=bed.matrix,
        b_ub=bed.limits,
        A_eq=bed.end_rows(0),
        b_eq=[xyz[-1, :, 2].mean(), slope],
        bounds=bed.bounds,
        method="highs",
        options={"time_limit": 2.0},
    )
    if not fit.success:
        return None
    bed_heights = np.repeat(fit.x[: len(station), None], 2, axis=1)
    trackbed = np.dstack((sections, bed_heights))
    top = np.dstack((sections, bed_heights + (rail_rise * burial)[:, None]))
    pavement = RailFormation(
        footprint,
        centre,
        SurfaceSampler(
            Mesh(top.reshape(-1, 3), profile_triangles(len(top), width=2)[:, ::-1]),
            xy_tolerance_m=4e-6,
        ),
        open_ends=tuple(shapely.linestrings(sections[[0, -1]])),
    )
    embedded = substring(axis, transition, axis.length)
    grooves = shapely.union_all(
        track_strips(
            [embedded], (recipe.gauge_m - FLANGEWAY_WIDTH_M) / 2, FLANGEWAY_WIDTH_M
        )
    ).intersection(footprint)
    return RailPlaza(pavement, trackbed, grooves)


def draw_rail_plaza(meshes, ground, faces, plaza):
    for material, points, triangles in earthwork_meshes(
        ground, faces, plaza.pavement, "paving", wall_material="retaining wall"
    ):
        if material != "paving":
            meshes.add(material, points, triangles)
            continue
        for part, xyz, indices in partition_triangles(
            points,
            triangles,
            np.zeros(len(triangles), dtype=int),
            {0: "paving", 1: "tram flangeway"},
            {1: plaza.flangeways},
        ):
            if part == "tram flangeway":
                edges = xyz[indices[:, [[0, 1], [1, 2], [2, 0]]]].reshape(-1, 2, 3)
                rims = boundary_edges(edges, plaza.flangeways.boundary)[:, ::-1]
                vertical_faces(meshes, part, rims, rims[:, :, 2] - FLANGEWAY_DEPTH_M)
                used, remap = np.unique(indices, return_inverse=True)
                xyz = xyz[used].copy()
                xyz[:, 2] -= FLANGEWAY_DEPTH_M
                indices = remap.reshape(indices.shape)
            meshes.add(part, xyz, indices)
