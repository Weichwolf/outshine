"""Evaluate two triangulated height surfaces on their common refinement."""

import numpy as np
import shapely
from scipy.spatial import cKDTree

from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.polygons import polygonal_area

CONTACT_TOLERANCE_M = 2e-6
FACE_SCAN_BATCH = 65536
OVERLAY_PAIR_BATCH = 262144


def incident_triangles(edges, surfaces):
    """Find shared XYZ sides in either winding and their incident faces."""
    if not len(edges):
        return
    tree = cKDTree(np.concatenate((edges, edges[:, ::-1])).reshape(-1, 6))
    xy = edges[:, :, :2].reshape(-1, 2)
    bounds = (
        xy.min(axis=0) - CONTACT_TOLERANCE_M,
        xy.max(axis=0) + CONTACT_TOLERANCE_M,
    )
    for points, faces in surfaces:
        cells = points[faces[scan_window_faces(points, faces, bounds)]]
        sides = cells[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 6)
        distance, index = tree.query(
            sides, p=np.inf, distance_upper_bound=CONTACT_TOLERANCE_M
        )
        hit = np.isfinite(distance)
        if hit.any():
            yield index[hit] % len(edges), cells[hit.reshape(-1, 3).any(axis=1)]


def triangle_weights(triangles, points):
    a, b, c = triangles.transpose(1, 0, 2)
    u, v, world = b - a, c - a, points - a
    cross = lambda x, y: x[:, 0] * y[:, 1] - x[:, 1] * y[:, 0]
    det = cross(u, v)
    beta, gamma = cross(world, v) / det, cross(u, world) / det
    return np.c_[1 - beta - gamma, beta, gamma]


def _local_panels(surface, lower, upper):
    xy = surface.vertices[:, :2]
    panels, indices = [], []
    for start in range(0, len(surface.triangles), FACE_SCAN_BATCH):
        triangles = xy[surface.triangles[start : start + FACE_SCAN_BATCH]]
        overlap = (triangles.max(axis=1) >= lower).all(axis=1) & (
            triangles.min(axis=1) <= upper
        ).all(axis=1)
        selected = np.flatnonzero(overlap)
        if len(selected):
            panels.append(shapely.polygons(triangles[selected]))
            indices.append(start + selected)
    if panels:
        return np.concatenate(panels), np.concatenate(indices)
    return np.empty(0, dtype=object), np.empty(0, dtype=int)


def _pair_batches(first, second):
    for start in range(0, len(first), OVERLAY_PAIR_BATCH):
        panels = first[start : start + OVERLAY_PAIR_BATCH]
        index = shapely.STRtree(panels)
        stride = OVERLAY_PAIR_BATCH // len(panels)
        for offset in range(0, len(second), stride):
            query, hits = index.query(second[offset : offset + stride], "intersects")
            if len(hits):
                order = np.lexsort((hits, query))
                yield hits[order] + start, query[order] + offset


def _empty_overlay():
    return np.empty((0, 2)), np.empty(0, dtype=int), np.empty(0, dtype=int)


def _overlap_batches(
    first, second, area, boundary, minimum_area=1e-9, *, clip_grid=None
):
    for i, j in _pair_batches(first, second):
        shared = shapely.intersection(second[j], first[i])
        if not boundary:
            panels = shapely.area(shared) > minimum_area
            shared, i, j = shared[panels], i[panels], j[panels]
        if clip_grid is not None:
            mixed = (
                shapely.get_type_id(shared) == shapely.GeometryType.GEOMETRYCOLLECTION
            )
            for index in np.flatnonzero(mixed):
                shared[index] = polygonal_area(shared[index])
        shared = shapely.intersection(shared, area, grid_size=clip_grid)
        valid = (
            ~shapely.is_empty(shared)
            if boundary
            else shapely.area(shared) > minimum_area
        )
        if valid.any():
            yield shared[valid], i[valid], j[valid]


def surface_overlay(surface, other, area, *, boundary=False):
    """Return contact coordinates with their original face indices on both meshes."""
    if area.is_empty:
        return _empty_overlay()
    point_contact = boundary and isinstance(area, shapely.Point)
    margin = CONTACT_TOLERANCE_M if point_contact else 0.0
    lower, upper = np.asarray(area.bounds).reshape(2, 2)
    first, original_first = _local_panels(surface, lower - margin, upper + margin)
    if not len(first):
        return _empty_overlay()
    second, original_second = _local_panels(other, lower - margin, upper + margin)
    if not len(second):
        return _empty_overlay()
    if point_contact:
        nearest = [
            ids[shapely.STRtree(panels).query_nearest(area, max_distance=margin)]
            for panels, ids in ((first, original_first), (second, original_second))
        ]
        if all(len(matches) for matches in nearest):
            return shapely.get_coordinates(area), *(
                np.array([matches.min()]) for matches in nearest
            )
        return _empty_overlay()

    points, from_first, from_second, boundary_parts = [], [], [], []
    for shared, i, j in _overlap_batches(first, second, area, boundary):
        if boundary:
            boundary_parts.append(shared)
        xy, owner = shapely.get_coordinates(shared, return_index=True)
        points.append(xy)
        from_first.append(original_first[i[owner]])
        from_second.append(original_second[j[owner]])
    if not points or (
        boundary
        and not shapely.union_all(np.concatenate(boundary_parts))
        .buffer(CONTACT_TOLERANCE_M)
        .covers(area)
    ):
        return _empty_overlay()

    xy = np.concatenate(points)
    i, j = np.concatenate(from_first), np.concatenate(from_second)
    if len(first) > OVERLAY_PAIR_BATCH:
        order = np.lexsort((i, j))
        return xy[order], i[order], j[order]
    return xy, i, j


def face_height(surface, faces, xy):
    triangle = surface.vertices[surface.triangles[faces]]
    return (triangle_weights(triangle[:, :, :2], xy) * triangle[:, :, 2]).sum(axis=1)


def has_matching_surface(surface, other, area, height_tolerance):
    area = polygonal_area(area)
    if area.is_empty:
        return False
    lower, upper = np.asarray(area.bounds).reshape(2, 2)
    first, f1 = _local_panels(surface, lower, upper)
    second, f2 = _local_panels(other, lower, upper)
    if not len(first) or not len(second):
        return False
    # Close coincident boundaries on a grid well inside the coverage tolerance.
    clip_grid = CONTACT_TOLERANCE_M / 64
    covered = []
    for shared, i, j in _overlap_batches(
        first,
        second,
        area,
        False,
        minimum_area=CONTACT_TOLERANCE_M**2,
        clip_grid=clip_grid,
    ):
        xy, owner = shapely.get_coordinates(shared, return_index=True)
        delta = face_height(surface, f1[i[owner]], xy)
        delta -= face_height(other, f2[j[owner]], xy)
        matching = np.ones(len(shared), dtype=bool)
        matching[owner[~(np.abs(delta) <= height_tolerance)]] = False
        covered.extend(shared[matching])
    if not covered:
        return False
    coverage = shapely.union_all(covered).buffer(CONTACT_TOLERANCE_M - clip_grid)
    return coverage.covers(area) or (
        area.difference(coverage).area <= CONTACT_TOLERANCE_M**2
    )
