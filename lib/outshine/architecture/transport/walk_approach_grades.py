"""Fit a passage through a sloping apron and feather it into the existing walk."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.route_sections import route_sections
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import height_on_triangles, project_triangles
from outshine.terrain.ground_surface import PASSAGE_WIDTH_M, indexed_surface_elevations

from .crossing_grades import AREA_TOLERANCE_M2, clip_grade_triangles
from .graded_footways import _fit_profile
from .passage_pavement import MINIMUM_END_CROSSFALL_REACH_M
from .road_grade_contacts import pavement_edge_profile, surface_index

EDGE_BLEND_M = 0.20
APRON_REACH_M = MINIMUM_END_CROSSFALL_REACH_M + 2.50


@dataclass(frozen=True, slots=True)
class ApronGrade:
    correction: Mesh
    footprint: shapely.Geometry
    pavement: tuple[np.ndarray, np.ndarray]
    stop: float
    outer_sections: np.ndarray


def approach_regrade(approach, line, native):
    width = approach.width - 2 * EDGE_BLEND_M
    start = approach.width / 6
    stop = min(line.length, APRON_REACH_M)
    if width <= PASSAGE_WIDTH_M or stop - start <= 2 * approach.width:
        return None
    course = substring(line, start, stop)
    layout = route_sections(course, width, spread_miters=True)
    if layout is None:
        return None
    index = surface_index(native)
    height = indexed_surface_elevations(
        (native.vertices, native.triangles), fitted_seams=True
    )
    floor = _fit_profile(
        approach, course, layout, native, index, height, (), prefer_low_edge=True
    )
    if floor is None:
        return None
    fitted = floor.surface.mesh
    native_xyz = native.vertices[native.triangles]
    fitted_xyz = fitted.vertices[fitted.triangles]
    target, base, cells = clip_grade_triangles(
        index.geometries, shapely.polygons(fitted_xyz[..., :2])
    )
    if abs(shapely.area(cells).sum() - floor.footprint.area) > 1e-5:
        return None
    planes = fitted_xyz[target].copy()
    planes[..., 2] -= height_on_triangles(planes[..., :2], native_xyz[base])
    vertices, faces = project_triangles(cells, planes)
    sections = layout[1]
    centre = sections.mean(axis=1, keepdims=True)
    outside = centre + (sections - centre) * (1 + 2 * EDGE_BLEND_M / width)
    shoulders = _shoulder_correction(sections, outside, native, index, fitted)
    if shoulders is None:
        return None
    collars = shapely.polygons(shoulders[..., :2])
    valid = shapely.area(collars) > AREA_TOLERANCE_M2
    collar = shapely.union_all(collars[valid])
    delta = Mesh(
        shoulders.reshape(-1, 3), np.arange(shoulders.size // 3).reshape(-1, 3)[valid]
    )
    edge = _apply_correction(native, delta, collar)
    if edge is None:
        return None
    points = np.concatenate((vertices[faces], shoulders)).reshape(-1, 3)
    triangles = points.reshape(-1, 3, 3)
    panels = shapely.polygons(triangles[..., :2])
    valid = shapely.area(panels) > AREA_TOLERANCE_M2
    domain = shapely.union_all(
        shapely.polygons(np.concatenate((outside[:-1], outside[1:, ::-1]), axis=1))
    )
    covered = shapely.union_all(panels[valid])
    if (
        covered.symmetric_difference(domain).area > 1e-5
        or shapely.area(panels[valid]).sum() - covered.area > 1e-5
    ):
        return None
    surface = (
        np.vstack((fitted.vertices, edge[0])),
        np.vstack((fitted.triangles, edge[1] + len(fitted.vertices))),
    )
    return ApronGrade(
        Mesh(points, np.arange(len(points)).reshape(-1, 3)[valid]),
        domain,
        surface,
        stop,
        outside,
    )


def _apply_correction(native, correction, domain):
    planes = correction.vertices[correction.triangles]
    xyz = native.vertices[native.triangles]
    owner, source, pieces = clip_grade_triangles(
        shapely.polygons(xyz[..., :2]), shapely.polygons(planes[..., :2])
    )
    if abs(shapely.area(pieces).sum() - domain.area) > 1e-5:
        return None
    revised = xyz[source].copy()
    revised[..., 2] += height_on_triangles(revised[..., :2], planes[owner])
    return project_triangles(pieces, revised)


def _shoulder_correction(sections, outside, native, native_index, fitted):
    fitted_index = surface_index(fitted)
    result = []
    for side in range(2):
        for inner, outer in zip(
            pairwise(sections[:, side]), pairwise(outside[:, side]), strict=True
        ):
            edge = shapely.LineString(inner)
            original = pavement_edge_profile(native, native_index, edge)
            replaced = pavement_edge_profile(fitted, fitted_index, edge)
            if original is None or replaced is None:
                return None
            anchor = np.asarray(inner[0])
            along = (np.asarray(inner[1]) - anchor) / edge.length
            profiles = [np.asarray(profile.coords) for profile in (original, replaced)]
            stations = [(profile[:, :2] - anchor) @ along for profile in profiles]
            knots = np.unique(np.round(np.concatenate(stations), 7))
            knots = np.r_[
                0,
                knots[
                    (knots > CONTACT_TOLERANCE_M)
                    & (knots < edge.length - CONTACT_TOLERANCE_M)
                ],
                edge.length,
            ]
            old, new = (
                np.interp(knots, s, profile[:, 2])
                for s, profile in zip(stations, profiles, strict=True)
            )
            rim = np.c_[anchor + knots[:, None] * along, new - old]
            rim[[0, -1], :2] = inner
            border = np.c_[
                outer[0] + knots[:, None] / edge.length * (outer[1] - outer[0]),
                np.zeros(len(knots)),
            ]
            border[[0, -1], :2] = outer
            panels = np.stack((rim[:-1], border[:-1], border[1:], rim[1:]), axis=1)
            result.extend((panels[:, [0, 1, 2]], panels[:, [0, 2, 3]]))
    return np.concatenate(result)
