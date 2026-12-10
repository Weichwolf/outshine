"""Regrade grounded pedestrian corridors while retaining the built end sections."""

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.sampling import SURFACE_FACE_LIMIT, SurfaceSampler
from outshine.terrain.ground_surface import PAVED_WALK_MATERIALS

from .bridge_passages import (
    PROFILE_SPACING_M,
    PassageRoute,
    floor_mesh,
    route_sections,
    solve_profiles,
)
from .passage_pavement import MAXIMUM_GRADE, sample_profile
from .retaining_contacts import retaining_heights, split_retaining_edges
from .road_grade_contacts import (
    pavement_edge_profile,
    pavement_route_profile,
    profile_grade,
    surface_index,
)


def _fit_profile(approach, line, layout, ground, index, height):
    stations, sections, _, footprint = layout
    ties = tuple(shapely.LineString(edge) for edge in sections[[0, -1]])
    profiles = tuple(pavement_edge_profile(ground, index, tie) for tie in ties)
    if any(profile is None for profile in profiles):
        return None
    columns = 3 + sum(len(profile.coords) - 2 for profile in profiles)
    if 2 * (len(stations) - 1) * (columns - 1) > SURFACE_FACE_LIMIT:
        return None
    route = PassageRoute(
        line,
        stations,
        sections,
        footprint,
        (),
        np.full(len(stations), -np.inf),
        approach.material,
        (),
    )
    sample = sample_profile(
        route, SimpleNamespace(heights=height), edge_profiles=profiles
    )
    if not np.isfinite(sample.prior).all() or not np.isfinite(sample.offsets).all():
        return None
    fitted = solve_profiles((route,), (sample,), (), ())
    if fitted is None:
        return None
    elevations = fitted[0][0]
    panels, gain, bias = sample.longitudinal_grade_terms(route)
    if np.any(abs(gain * np.diff(elevations)[panels] + bias) > MAXIMUM_GRADE + 1e-7):
        return None
    floor = floor_mesh(route, elevations, sample)
    return floor, ties


def _retaining_sections(floor, index, height):
    walls = []
    sections = floor.route.sections
    for side in (sections[:, 0], sections[::-1, 1]):
        edge_z = floor.surface.partition_heights(side)
        if not np.isfinite(edge_z).all():
            return None
        line = np.c_[side, edge_z]
        edges = split_retaining_edges(np.stack((line[:-1], line[1:]), axis=1), index)
        contacts = retaining_heights(edges, height)
        if contacts is None:
            return None
        walls.append(contacts)
    return tuple(walls)


def grade_relative_walks(approaches, vertices, triangles, protected):
    occupied = protected
    for approach in approaches:
        course, width = approach.course, approach.width
        if approach.material not in PAVED_WALK_MATERIALS or course.length <= width:
            continue
        if (
            4 * (np.ceil(course.length / PROFILE_SPACING_M) + len(course.coords))
            > SURFACE_FACE_LIMIT
        ):
            continue
        bounds = np.asarray(approach.footprint.bounds) + width * np.array(
            [-1, -1, 1, 1]
        )
        points, faces = crop_triangles(vertices, triangles, bounds)
        triangles_xy = points[faces, :2]
        u, v = (triangles_xy[:, 1:] - triangles_xy[:, :1]).transpose(1, 0, 2)
        faces = faces[u[:, 0] * v[:, 1] != u[:, 1] * v[:, 0]]
        if not 0 < len(faces) <= SURFACE_FACE_LIMIT:
            continue
        ground = Mesh(points, faces)
        index = surface_index(ground)
        old = pavement_route_profile(ground, index, course)
        if old is None or profile_grade(old) <= MAXIMUM_GRADE:
            continue
        height = SurfaceSampler(ground, xy_tolerance_m=2e-6).partition_heights
        offsets = ((0, 0), (width, 0), (0, width), (width, width), (2 * width, width))
        for first, last in offsets:
            if course.length - first - last <= width:
                continue
            line = substring(course, first, course.length - last)
            layout = route_sections(line, width, spread_miters=True)
            if layout is None:
                continue
            footprint = layout[-1]
            if footprint.intersection(occupied).area > 1e-6:
                continue
            fitted = _fit_profile(approach, line, layout, ground, index, height)
            if fitted is None:
                continue
            floor, ties = fitted
            walls = _retaining_sections(floor, index, height)
            if walls is None:
                continue
            occupied = occupied.union(footprint)
            floor = replace(floor, joined_edge=ties[0], side_openings=(ties[1],))
            yield floor, walls
            break
