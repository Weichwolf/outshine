"""Carry retained ramp surfaces and walls through a shared ground edit."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import weld_triangle_corners
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M, has_matching_surface
from outshine.geometry.triangle_projection import height_on_triangles, project_triangles
from outshine.terrain.ground_surface import SOIL_MATERIALS, replace_terrain_patch
from outshine.terrain.wall_ground import WallGround

from .crossing_grades import clip_grade_triangles
from .retaining_contacts import retaining_ground_contacts, split_retaining_edges


def ramp_grade_bands(floor, project, work):
    sections = floor.route.sections
    left, right = sections.transpose(1, 0, 2)
    panels = shapely.polygons(
        np.stack((left[:-1], right[:-1], right[1:], left[1:]), axis=1)
    )
    before, after = floor.route.station[:-1], floor.route.station[1:]
    rest = np.zeros(len(panels), dtype=bool)
    for start, stop in floor.route.level_intervals:
        rest |= (before >= start) & (after <= stop)

    selected = shapely.intersects(panels, work)
    directions = np.diff(sections.mean(axis=1), axis=0)
    lengths = np.linalg.norm(directions, axis=1)
    rest |= lengths <= CONTACT_TOLERANCE_M
    stationary = project(shapely.union_all(panels[rest & selected]))
    live = np.flatnonzero(selected & ~rest)
    forward = directions[live] / lengths[live, None]
    return stationary, tuple(zip(project(panels[live]), forward, strict=True))


def refit_ramp(floor, walls, correction, affected):
    mesh = floor.surface.mesh
    triangles = correction.vertices[correction.triangles]
    cells = shapely.polygons(triangles[..., :2])
    native = mesh.vertices[mesh.triangles]
    hit, source, pieces = clip_grade_triangles(shapely.polygons(native[..., :2]), cells)
    if not len(pieces):
        return floor, walls
    raised = native[source].copy()
    raised[..., 2] += height_on_triangles(raised[..., :2], triangles[hit])
    inserted = project_triangles(pieces, raised)
    points, faces = replace_terrain_patch(
        mesh.vertices, mesh.triangles, *inserted, footprint=affected
    )
    points, faces = weld_triangle_corners(
        points[faces].reshape(-1, 3), CONTACT_TOLERANCE_M * 0.01
    )
    _, unique = np.unique(np.sort(faces, axis=1), axis=0, return_index=True)
    faces = faces[np.sort(unique)]
    panels = shapely.polygons(points[faces, :2])
    valid = shapely.area(panels) > CONTACT_TOLERANCE_M**2
    if (
        not shapely.union_all(panels[valid])
        .buffer(CONTACT_TOLERANCE_M)
        .covers(floor.footprint)
    ):
        return None
    try:
        surface = replace(floor.surface, mesh=Mesh(points, faces[valid]))
    except ValueError:
        return None
    floor = replace(floor, surface=surface, breaks=shapely.boundary(panels[valid]))

    index = shapely.STRtree(cells)
    updated = []
    for edges, heights in walls:
        combined = np.concatenate((edges, heights[..., None]), axis=2)
        split = split_retaining_edges(combined, index)
        inside = shapely.intersects_xy(affected, *split[..., :2].mean(axis=1).T)
        midpoints = split[inside, :, :2].mean(axis=1)
        if len(midpoints):
            owner = index.nearest(shapely.points(midpoints))
            delta = height_on_triangles(split[inside, :, :2], triangles[owner])
            split[inside, :, 2:] += delta[..., None]
        updated.append((split[..., :3], split[..., 3]))
    return floor, tuple(updated)


def reseat_ramp_pavement(ramps, surfaces, area):
    rebuilt = []
    empty = shapely.STRtree([])
    for floor, walls in ramps:
        shared = floor.footprint.intersection(area)
        if shared.area <= CONTACT_TOLERANCE_M**2:
            rebuilt.append((floor, walls))
            continue
        native = floor.surface.mesh
        ground = Mesh(*crop_triangles(*surfaces[floor.route.material], shared.bounds))
        xyz = ground.vertices[ground.triangles]
        cells = shapely.intersection(shapely.polygons(xyz[:, :, :2]), shared)
        active = shapely.area(cells) > CONTACT_TOLERANCE_M**2
        vertices, faces = project_triangles(cells[active], xyz[active])
        mesh = Mesh(
            *replace_terrain_patch(
                native.vertices, native.triangles, vertices, faces, footprint=shared
            )
        )
        if not has_matching_surface(mesh, ground, shared, CONTACT_TOLERANCE_M):
            return None
        try:
            surface = replace(floor.surface, mesh=mesh)
        except ValueError:
            return None
        triangles = mesh.vertices[mesh.triangles]
        panels = shapely.polygons(triangles[:, :, :2])
        index = shapely.STRtree(panels)
        upper = WallGround.from_triangles(triangles)
        outside = floor.footprint.envelope.buffer(1).difference(area)
        revised = []
        for edges, heights in walls:
            combined = np.concatenate((edges, heights[..., None]), axis=2)
            fixed = split_retaining_edges(combined, empty, outside)
            revised.append((fixed[..., :3], fixed[..., 3]))
            moving = split_retaining_edges(combined, index, area)
            top = moving[..., :3].copy()
            top[..., 2] = upper.heights(
                top[..., :2].reshape(-1, 2), tolerance=2 * CONTACT_TOLERANCE_M
            ).reshape(-1, 2)
            if not np.isfinite(top).all():
                return None
            revised.append((top, moving[..., 3]))
        rebuilt.append(
            (
                replace(floor, surface=surface, breaks=shapely.boundary(panels)),
                tuple(revised),
            )
        )
    return seat_runoff_walls(tuple(rebuilt), surfaces, area)


def seat_runoff_walls(ramps, surfaces, area):
    contact = area.buffer(2 * CONTACT_TOLERANCE_M)
    bounds = contact.buffer(8 * CONTACT_TOLERANCE_M).bounds
    panels = []
    for name in SOIL_MATERIALS:
        vertices, faces = crop_triangles(*surfaces[name], bounds)
        panels.append(vertices[faces])
    triangles = np.concatenate(panels)
    index = shapely.STRtree(shapely.polygons(triangles[..., :2]))
    points = triangles.reshape(-1, 3)
    ground = Mesh(points, np.arange(len(points)).reshape(-1, 3))
    outside = (
        shapely.union_all([contact, *(floor.footprint for floor, _ in ramps)])
        .envelope.buffer(1)
        .difference(contact)
    )
    empty = shapely.STRtree([])
    updated = []
    for floor, walls in ramps:
        if not floor.footprint.intersects(contact):
            updated.append((floor, walls))
            continue
        retained = []
        for edges, heights in walls:
            combined = np.concatenate((edges, heights[..., None]), axis=2)
            fixed = split_retaining_edges(combined, empty, outside)
            moved = split_retaining_edges(edges, empty, contact)
            supported = retaining_ground_contacts(moved, ground, index, contact)
            if supported is None:
                return None
            retained.extend(((fixed[..., :3], fixed[..., 3]), supported))
        updated.append((floor, tuple(retained)))
    return tuple(updated)
