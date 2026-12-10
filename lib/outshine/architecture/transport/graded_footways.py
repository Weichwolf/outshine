"""Regrade grounded pedestrian corridors while retaining the built end sections."""

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import weld_triangle_corners
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.sampling import SURFACE_FACE_LIMIT, SurfaceSampler
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    cut_terrain,
    route_area,
)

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
from .walk_end_alignment import CONTACT_REACH_WIDTHS, realigned_walk_layouts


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


def _fit_profile(
    approach,
    line,
    layout,
    ground,
    index,
    height,
    levels,
    *,
    prefer_low_edge=False,
    end_profile=None,
):
    stations, sections, _, footprint = layout
    ties = tuple(shapely.LineString(edge) for edge in sections[[0, -1]])
    profiles = (
        pavement_edge_profile(ground, index, ties[0]),
        pavement_edge_profile(ground, index, ties[1])
        if end_profile is None
        else end_profile,
    )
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
    if prefer_low_edge:
        low = sample.prior.copy()
        ground_z = height(sample.points) - sample.offsets
        np.minimum.at(low, sample.sections, ground_z)
        low[[0, -1]] = sample.prior[[0, -1]]
        if not np.isfinite(low).all():
            return None
        sample = replace(sample, prior=low)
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


def _fit_walk_lead(approach, guide, floor, start, merge, ground, index, height, levels):
    source = floor.route
    shift = guide.length - source.line.length
    stations = source.station if start else source.station[-1] - source.station[::-1]
    sections = source.sections if start else source.sections[::-1, ::-1]
    past = np.flatnonzero(
        (stations > merge + approach.width) & (stations + shift < levels[0][0])
    )
    mesh = floor.surface.mesh
    previous_index = surface_index(mesh)
    for seam in past[:3]:
        prefix = substring(guide, 0, stations[seam] + shift)
        layout = route_sections(prefix, approach.width, spread_miters=True)
        if layout is None or not np.allclose(
            layout[1][-1], sections[seam], atol=CONTACT_TOLERANCE_M, rtol=0
        ):
            continue
        tie = shapely.LineString(layout[1][-1])
        end = pavement_edge_profile(mesh, previous_index, tie)
        if end is None:
            continue
        new = _fit_profile(
            approach, prefix, layout, ground, index, height, (), end_profile=end
        )
        if new is None:
            continue
        approach_z = new.surface.partition_heights(layout[1][-2:].mean(axis=1))
        retained_z = floor.surface.partition_heights(
            sections[seam : seam + 2].mean(axis=1)
        )
        rises = np.diff(np.stack((approach_z, retained_z)), axis=1).ravel()
        steps = np.r_[np.diff(layout[0][-2:]), np.diff(stations[seam : seam + 2])]
        if (
            not np.isfinite(rises).all()
            or abs(approach_z[-1] - retained_z[0]) > CONTACT_TOLERANCE_M
            or abs(np.diff(rises / steps)[0]) > GRADE_CHANGE_PER_M * steps.mean() + 1e-7
        ):
            continue
        old = sections[: seam + 1]
        removed = shapely.union_all(
            shapely.polygons(np.concatenate((old[:-1], old[1:, ::-1]), axis=1)),
            grid_size=1e-6,
        )
        keep, topology = cut_terrain(mesh.vertices, mesh.triangles, removed)
        patch = new.surface.mesh
        points, faces = weld_triangle_corners(
            np.concatenate((patch.vertices[patch.triangles], keep[topology])).reshape(
                -1, 3
            ),
            CONTACT_TOLERANCE_M * 0.01,
        )
        panels = shapely.polygons(points[faces, :2])
        valid = shapely.area(panels) > CONTACT_TOLERANCE_M**2
        revised = replace(
            source,
            line=guide,
            sections=np.concatenate((layout[1][:-1], sections[seam:])),
            station=np.r_[layout[0][:-1], stations[seam:] + shift],
            footprint=source.footprint.difference(removed).union(new.footprint),
            floor=np.full(len(layout[0]) + len(stations) - seam - 1, -np.inf),
            level_intervals=levels,
        )
        if (
            not shapely.union_all(panels[valid])
            .buffer(CONTACT_TOLERANCE_M)
            .covers(revised.footprint)
        ):
            continue
        try:
            surface = replace(floor.surface, mesh=Mesh(points, faces[valid]))
        except ValueError:
            continue
        return replace(
            floor,
            route=revised,
            surface=surface,
            breaks=shapely.boundary(panels[valid]),
            joined_edge=new.joined_edge,
            side_openings=(shapely.LineString(sections[-1]),),
        )
    return None


def _realign_walk_end(
    approach, floor, ground, index, height, occupied, other_walks, walks, crossings
):
    course, width = approach.course, approach.width
    line = floor.route.line
    landings = floor.route.level_intervals
    low, high = shapely.line_locate_point(course, shapely.get_point(line, [0, -1]))
    tails = (substring(course, 0, low), substring(course, high, course.length))
    grades = []
    for tail in tails:
        if tail.length <= CONTACT_TOLERANCE_M:
            grades.append(0.0)
            continue
        profile = pavement_route_profile(ground, index, tail)
        grades.append(np.inf if profile is None else profile_grade(profile))
    if (grades[0] > MAXIMUM_GRADE) == (grades[1] > MAXIMUM_GRADE):
        return None
    at_start = grades[0] > MAXIMUM_GRADE
    origin = shapely.get_point(course, 0 if at_start else -1)
    if not shapely.dwithin(walks, origin, CONTACT_TOLERANCE_M) or (
        shapely.dwithin(crossings, origin, CONTACT_TOLERANCE_M)
    ):
        return None
    tail = tails[1] if at_start else tails[0].reverse()
    if not at_start:
        line = line.reverse()
        landings = tuple(
            (line.length - b, line.length - a) for a, b in reversed(landings)
        )
    extent = shapely.box(*shapely.bounds(course)).buffer(
        (CONTACT_REACH_WIDTHS + 1) * width, quad_segs=1
    )
    walks = walks.intersection(extent)
    occupied = shapely.union_all(
        [
            occupied.intersection(extent),
            *(geometry.intersection(extent) for geometry in other_walks),
        ]
    )
    for guide, layout, levels, merge in realigned_walk_layouts(
        line,
        shapely.get_coordinates(origin)[0],
        width,
        ground,
        index,
        walks,
        occupied,
        landings=landings,
    ):
        fitted = (
            _fit_walk_lead(
                approach, guide, floor, at_start, merge, ground, index, height, levels
            )
            if levels
            else _fit_profile(approach, guide, layout, ground, index, height, levels)
        )
        if fitted is None or fitted.footprint.intersection(occupied).area > 1e-5:
            continue
        walls = _retaining_sections(fitted, index, height)
        if walls is None:
            continue
        coords = list(guide.coords)
        if tail.length > CONTACT_TOLERANCE_M:
            coords.extend(tail.coords[1:])
        updated = shapely.LineString(coords)
        if not at_start:
            updated = updated.reverse()
        footprint = fitted.footprint
        if levels:
            retired = floor.footprint.difference(footprint, grid_size=1e-6)
            added = footprint.difference(floor.footprint, grid_size=1e-6)
            footprint = approach.footprint.difference(retired, grid_size=1e-6).union(
                added, grid_size=1e-6
            )
        elif tail.length > CONTACT_TOLERANCE_M:
            footprint = footprint.union(route_area(tail, width))
        terminal = approach.terminal
        if shapely.dwithin(terminal, origin, CONTACT_TOLERANCE_M):
            terminal = shapely.get_point(guide, 0)
        return (
            replace(approach, course=updated, footprint=footprint, terminal=terminal),
            fitted,
            walls,
        )
    return None


def grade_relative_walks(
    approaches, vertices, triangles, protected, crossing_approaches, retained_walks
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
        bounds = np.asarray(approach.footprint.bounds) + (
            (CONTACT_REACH_WIDTHS + 1) * width * np.array([-1, -1, 1, 1])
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
            realigned = _realign_walk_end(
                approach,
                floor,
                ground,
                index,
                height,
                occupied,
                (a.footprint for a in approaches if a is not approach),
                retained_walks,
                crossing_approaches,
            )
            proposed = approach
            if realigned is not None:
                proposed, floor, walls = realigned
                occupied = occupied.union(proposed.footprint)
            occupied = occupied.union(floor.footprint)
            yield approach, (proposed, floor, walls)
