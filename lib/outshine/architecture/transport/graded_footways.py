"""Regrade grounded pedestrian corridors while retaining the built end sections."""

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.sampling import SURFACE_FACE_LIMIT, SurfaceSampler
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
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
    GRADE_CHANGE_PER_M,
    pavement_edge_profile,
    pavement_route_profile,
    profile_grade,
    surface_index,
)


def _rest_intervals(line, width, rise):
    depth = width
    transition = MAXIMUM_GRADE / GRADE_CHANGE_PER_M
    pitch = depth + 2 * transition
    spare = line.length - abs(rise) / MAXIMUM_GRADE
    # Each transition pair loses the same rise as one flat transition length.
    maximum = int(min(spare // (depth + transition), line.length // pitch))
    if maximum < 1:
        return
    knots = np.r_[0.0, np.linalg.norm(np.diff(line.coords, axis=0), axis=1).cumsum()]
    lower = np.maximum(knots[:-1] + width, pitch / 2)
    upper = np.minimum(knots[1:] - width, line.length - pitch / 2)
    for count in dict.fromkeys((maximum, max(1, maximum // 2), 1)):
        centres = []
        for index, target in enumerate(np.linspace(0.0, line.length, count + 2)[1:-1]):
            left = np.maximum(lower, centres[-1] + pitch) if centres else lower
            right = np.minimum(upper, line.length - (count - index - 0.5) * pitch)
            valid = left <= right
            if not valid.any():
                break
            choices = np.clip(target, left[valid], right[valid])
            centres.append(float(choices[np.argmin(abs(choices - target))]))
        if len(centres) == count:
            yield tuple((c - depth / 2, c + depth / 2) for c in centres)


def _fit_profile(approach, line, layout, ground, index, height, levels):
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
        level_intervals=levels,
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
    for low, high in levels:
        on = (stations[sample.sections] >= low) & (stations[sample.sections] <= high)
        if np.ptp(floor.surface.mesh.vertices[on, 2]) > 2e-6:
            return None
    return replace(floor, joined_edge=ties[0], side_openings=(ties[1],))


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


def _contact_setbacks(course, width, occupied):
    layout = route_sections(course, width, spread_miters=True)
    if layout is None:
        return 0.0, 0.0
    first = last = 0.0
    tolerance = CONTACT_TOLERANCE_M
    overlap = layout[-1].intersection(occupied)
    for part in shapely.get_parts(overlap):
        if part.area <= tolerance**2:
            continue
        vertices = shapely.points(shapely.get_coordinates(part))
        stations = shapely.line_locate_point(course, vertices)
        low, high = stations.min(), stations.max()
        if low <= tolerance:
            first = max(first, high + tolerance)
        if high >= course.length - tolerance:
            last = max(last, course.length - low + tolerance)
    return first, last


def _seated_walk(approach, ground, index, height, occupied, crossing_approaches):
    course, width = approach.course, approach.width
    measured = np.asarray(_contact_setbacks(course, width, occupied))
    at_crossing = shapely.dwithin(
        crossing_approaches, shapely.get_point(course, [0, -1]), CONTACT_TOLERANCE_M
    )
    close = np.maximum(measured, np.where(at_crossing, width, 0.0))
    retreat = (close + np.maximum(close, width)) / 2
    offsets = (
        tuple(close),
        tuple(retreat),
        (0, 0),
        (width, 0),
        (0, width),
        (width, width),
        (2 * width, width),
    )
    for first, last in dict.fromkeys(offsets):
        if course.length - first - last <= width:
            continue
        line = substring(course, first, course.length - last)
        seats = height(shapely.get_coordinates(line)[[0, -1]])
        if not np.isfinite(seats).all():
            continue
        for levels in (*_rest_intervals(line, width, seats[1] - seats[0]), ()):
            layout = route_sections(
                line,
                width,
                spread_miters=True,
                fixed_stations=tuple(
                    value for interval in levels for value in interval
                ),
            )
            if layout is None or layout[-1].intersection(occupied).area > 1e-6:
                continue
            floor = _fit_profile(approach, line, layout, ground, index, height, levels)
            if floor is None:
                continue
            walls = _retaining_sections(floor, index, height)
            if walls is not None:
                return floor, walls
    return None


def grade_relative_walks(
    approaches, vertices, triangles, protected, crossing_approaches
):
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
        fitted = _seated_walk(
            approach, ground, index, height, occupied, crossing_approaches
        )
        if fitted is not None:
            floor, walls = fitted
            occupied = occupied.union(floor.footprint)
            yield floor, walls
