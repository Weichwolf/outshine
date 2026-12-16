"""Overlapping clay courses on exposed roof planes and rounded ridge covers."""

import numpy as np
import shapely

from .facade_geometry import face_grid

GAUGE_M = 0.34
TILE_WIDTH_M = 0.28
FINISHES = ("fired clay", "light clay", "dark clay")


def draw_courses(meshes, plan, gradient, intercept, eave, finishes=FINISHES):
    slope = np.linalg.norm(gradient)
    x, y = gradient / slope
    axes = np.array([[x, y], [-y, x]])
    pitch = GAUGE_M / np.hypot(1, slope)
    origin = (eave - intercept) / slope
    uv = shapely.get_coordinates(plan) @ axes.T
    (lo, left), (hi, right) = uv.min(axis=0), uv.max(axis=0)
    rows = np.arange(np.floor((lo - origin) / pitch), np.ceil((hi - origin) / pitch))
    cols = np.arange(-1, np.ceil((right - left) / TILE_WIDTH_M))
    row, col = np.stack(np.meshgrid(rows, cols)).reshape(2, -1)
    start = origin + row * pitch
    side = left + (col + 0.5 * (row % 2)) * TILE_WIDTH_M
    low = np.column_stack((start, side + 0.003))
    rectangles = low[:, None, :] + np.array(
        [[0, 0], [pitch, 0], [pitch, TILE_WIDTH_M - 0.006], [0, TILE_WIDTH_M - 0.006]]
    )
    grid = shapely.polygons(rectangles)
    local = shapely.transform(plan, lambda points: np.einsum("ij,kj->ik", points, axes))
    shapely.prepare(local)
    inside = shapely.covers(local, grid)
    owner = np.repeat(np.flatnonzero(inside), 2)
    corners = rectangles[inside][:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3, 2)
    border = np.flatnonzero(~inside & shapely.intersects(local, grid))
    if len(border):
        pieces = shapely.intersection(grid[border], local)
        faces, parent = shapely.get_parts(
            shapely.constrained_delaunay_triangles(pieces), return_index=True
        )
        valid = shapely.area(faces) > 1e-8
        cut = shapely.get_coordinates(shapely.orient_polygons(faces[valid])).reshape(
            -1, 4, 2
        )
        corners = np.concatenate((corners, cut[:, :3]))
        owner = np.concatenate((owner, border[parent[valid]]))
    if not len(owner):
        return
    xy = corners @ axes
    lap = 0.015 - 0.011 * (corners[:, :, 0] - start[owner, None]) / pitch
    tops = np.dstack((xy, xy @ gradient + intercept + lap))
    # Derive firing variation from the roof grid, independent of the camera.
    shade = (row.astype(int) * 73856093 ^ col.astype(int) * 19349663) % 13
    finish = np.where(shade < 9, 0, np.where(shade < 11, 1, 2))
    for index, material in enumerate(finishes):
        points = tops[finish[owner] == index].reshape(-1, 3)
        if len(points):
            meshes.add(material, points, np.arange(len(points)).reshape(-1, 3))

    lower = np.isclose(corners[:, :, 0], start[owner, None], rtol=0, atol=1e-7)
    face, edge = np.nonzero(lower & np.roll(lower, -1, axis=1))
    if len(face):
        lip = tops[face[:, None], (edge[:, None] + [0, 1]) % 3]
        foot = lip[:, ::-1].copy()
        foot[:, :, 2] = foot[:, :, :2] @ gradient + intercept
        meshes.add(
            finishes[2],
            np.concatenate((lip, foot), axis=1)[:, ::-1].reshape(-1, 3),
            face_grid(len(face)),
        )


def draw_ridges(meshes, triangles, material="dark clay"):
    edges = triangles[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2, 3)
    opposite = np.roll(triangles, 1, axis=1).reshape(-1, 3)
    pairs = {tuple(edge.ravel()): i for i, edge in enumerate(edges.round(7))}
    ridges = []
    for i, edge in enumerate(edges):
        j = pairs.get(tuple(edge[::-1].round(7).ravel()))
        if j is None or j <= i:
            continue
        a, b = edge
        delta = b - a
        length = np.linalg.norm(delta[:2])
        if length < 0.35:
            continue
        normal = np.cross(delta, opposite[i] - a)
        if normal[2] < 0:
            normal *= -1
        if normal @ (opposite[j] - a) >= -1e-6 * np.linalg.norm(normal):
            continue
        x, y = delta[:2] / length
        angle = np.linspace(0, np.pi, 9)
        section = np.cos(angle)[:, None] * np.array([-y, x, 0]) * 0.135
        section[:, 2] = np.sin(angle) * 0.13
        # Return each skirt into its supporting plane.
        for side, k in ((0, i), (-1, j)):
            n = np.cross(delta, opposite[k] - a)
            if abs(n[2]) > 1e-8:
                section[side, 2] = np.clip(-n[:2] @ section[side, :2] / n[2], -0.30, 0)
        ridges.append(edge[None, :, :] + section[:, None, :])
    if ridges:
        runs = np.asarray(ridges)
        cover = np.concatenate((runs[:, :-1], runs[:, 1:, ::-1]), axis=2).reshape(
            -1, 4, 3
        )
        meshes.add(material, cover[:, ::-1].reshape(-1, 3), face_grid(len(cover)))

        # Seal both ends of each arched cover with a fan from the ridge line.
        for end in (0, 1):
            arc = runs[:, :, end]
            centre = (arc[:, 0] + arc[:, -1]) * 0.5
            fan = np.stack(
                (
                    np.broadcast_to(centre[:, None], arc[:, :-1].shape),
                    arc[:, :-1],
                    arc[:, 1:],
                ),
                axis=2,
            )
            points = (fan if end else fan[:, :, ::-1]).reshape(-1, 3)
            meshes.add(material, points, np.arange(len(points)).reshape(-1, 3))
