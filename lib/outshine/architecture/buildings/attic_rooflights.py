"""Fit opening rows to connected planes of occupied pitched roofs."""

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import add_polygon_cap
from outshine.geometry.polygons import polygons
from outshine.materials.glazing import WINDOW_GLAZING

from .clay_roof import GAUGE_M, draw_courses, draw_ridges
from .facade_layout import BAY_PITCH_M, STOREY_PITCH_M
from .roof_finish import pitched_finish
from .rooflight_panels import DEPTH_M, FRAME_MATERIAL, GLASS_MATERIAL, template

WIDTH_M = 1.14
LENGTH_M = 1.40


def _row(plan, axes, slope, eave_run):
    xy = shapely.get_coordinates(plan) @ axes.T
    (low, left), (high, right) = xy.min(axis=0), xy.max(axis=0)
    length = LENGTH_M / np.hypot(1, slope)
    # Keep the lower reveal above the attic sill and the upper one below the ridge.
    run = max(low + 0.65, eave_run + 0.85 / slope)
    if run + length + 0.45 > high:
        return
    pitch = (
        BAY_PITCH_M if (high - eave_run) * slope >= STOREY_PITCH_M else 2 * BAY_PITCH_M
    )
    count = max(1, round((right - left) / pitch))
    along = left + (np.arange(count) + 0.5) * ((right - left) / count)
    origins = np.column_stack((np.full(count, run), along - WIDTH_M / 2)) @ axes
    corners = np.array([[0, 0], [length, 0], [length, WIDTH_M], [0, WIDTH_M]])
    frames = shapely.polygons(origins[:, None, :] + corners @ axes)
    clear = plan.buffer(-0.45)
    keep = shapely.covers(clear, frames)
    if keep.any():
        return origins[keep], frames[keep], length


def _cut_row(meshes, plan, gradient, intercept, eave):
    slope = np.linalg.norm(gradient)
    x, y = gradient / slope
    axes = np.array([[x, y], [-y, x]])
    row = _row(plan, axes, slope, (eave - intercept) / slope)
    if row is None:
        return plan
    xy, holes, length = row
    origins = np.column_stack((xy, xy @ gradient + intercept + DEPTH_M))
    panel = template(length, WIDTH_M, slope)
    points = panel["vertices"].copy()
    points[:, :2] = points[:, :2] @ axes
    triangles = points[panel["faces"]]
    for name, mask in (
        ("frame", panel["materials"] == FRAME_MATERIAL),
        (WINDOW_GLAZING, panel["materials"] == GLASS_MATERIAL),
    ):
        vertices = (triangles[mask].reshape(-1, 3) + origins[:, None, :]).reshape(-1, 3)
        meshes.add(name, vertices, np.arange(len(vertices)).reshape(-1, 3))
    return plan.difference(shapely.MultiPolygon(holes))


def _planes(triangles):
    edges = triangles[:, 1:] - triangles[:, :1]
    normals = np.cross(edges[:, 0], edges[:, 1])
    valid = np.flatnonzero(abs(normals[:, 2]) > 1e-8)
    gradients = -normals[valid, :2] / normals[valid, 2:3]
    intercepts = triangles[valid, 0, 2] - (gradients * triangles[valid, 0, :2]).sum(
        axis=1
    )
    planes = np.column_stack((gradients, intercepts))
    _, groups = np.unique(planes.round(7), axis=0, return_inverse=True)
    for group in np.unique(groups):
        selected = groups == group
        gx, gy, z = planes[selected][0]
        yield valid[selected], np.array([gx, gy]), z


def _draw_plane(
    meshes, faces, gradient, intercept, eave, windows, tiles, skirts, finish
):
    plan = shapely.union_all(shapely.polygons(faces))
    parts = list(polygons(plan))
    cuts = (
        [_cut_row(meshes, part, gradient, intercept, eave) for part in parts]
        if windows
        else parts
    )
    if tiles:
        covering = cuts
        if skirts:
            edges = np.concatenate(skirts)
            heights = edges[:, :, :2] @ gradient + intercept
            aligned = np.all(abs(heights - edges[:, :, 2]) < 1e-6, axis=1)
            strips = shapely.polygons(edges[aligned, :, :2])
            covering = polygons(shapely.union_all([*cuts, *strips], grid_size=1e-7))
        for field in covering:
            draw_courses(meshes, field, gradient, intercept, eave, finish.courses)
    if all(cut is part for cut, part in zip(cuts, parts, strict=True)):
        return False
    for cut in cuts:
        add_polygon_cap(meshes, finish.field, cut, lambda xy: xy @ gradient + intercept)
    return True


def draw_pitched_surface(meshes, roof, tags, view, skirts=(), *, finish=None):
    triangles = roof.surface.reshape(-1, 3, 3)
    plain = np.ones(len(triangles), dtype=bool)
    windows = (
        roof.surface[:, 2].max() - roof.eave >= 2
        and tags.get("historic") in (None, "no", False)
        and tags.get("roof:windows") != "no"
        and tags.get("roof:levels") not in (0, "0")
        and tags.get("building")
        not in {"church", "cathedral", "garage", "shed", "warehouse", "industrial"}
    )
    finish = finish or pitched_finish(tags)
    clay = bool(finish.courses)
    eye = np.r_[view.eye, view.elevation]
    if clay or windows:
        for indices, gradient, z in _planes(triangles):
            if (
                view.elevation <= roof.eave
                and view.elevation <= gradient @ view.eye + z
            ):
                continue
            faces = triangles[indices, :, :2]
            distance = np.linalg.norm(triangles[indices].mean(axis=(0, 1)) - eye)
            if distance * 5 > view.focal * WIDTH_M or np.linalg.norm(gradient) < 0.15:
                continue
            tiles = clay and distance * 5 < view.focal * GAUGE_M
            if (windows or tiles) and _draw_plane(
                meshes, faces, gradient, z, roof.eave, windows, tiles, skirts, finish
            ):
                plain[indices] = False
        if (
            clay
            and np.linalg.norm(triangles.mean(axis=(0, 1)) - eye) < view.focal * 0.14
        ):
            draw_ridges(
                meshes,
                np.concatenate((triangles, *skirts)) if skirts else triangles,
                finish.courses[2],
            )
    if plain.any():
        vertices = triangles[plain].reshape(-1, 3)
        meshes.add(finish.field, vertices, np.arange(len(vertices)).reshape(-1, 3))
