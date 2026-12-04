"""Evaluate two triangulated height surfaces on their common refinement."""

import numpy as np
import shapely

CONTACT_TOLERANCE_M = 2e-6


def triangle_weights(triangles, points):
    a, b, c = triangles.transpose(1, 0, 2)
    u, v, world = b - a, c - a, points - a
    cross = lambda x, y: x[:, 0] * y[:, 1] - x[:, 1] * y[:, 0]
    det = cross(u, v)
    beta, gamma = cross(world, v) / det, cross(u, world) / det
    return np.c_[1 - beta - gamma, beta, gamma]


def surface_overlay(surface, other, area, *, boundary=False):
    first = shapely.polygons(surface.vertices[surface.triangles, :2])
    second = shapely.polygons(other.vertices[other.triangles, :2])
    if boundary and isinstance(area, shapely.Point):
        indices = [
            shapely.STRtree(faces).query_nearest(area, max_distance=CONTACT_TOLERANCE_M)
            for faces in (first, second)
        ]
        if all(len(matches) for matches in indices):
            return shapely.get_coordinates(area), *(
                np.array([matches.min()]) for matches in indices
            )
        return np.empty((0, 2)), np.empty(0, dtype=int), np.empty(0, dtype=int)
    i, j = shapely.STRtree(first).query(second, "intersects")
    shared = shapely.intersection(shapely.intersection(second[i], first[j]), area)
    if boundary:
        valid = ~shapely.is_empty(shared)
        if (
            not shapely.union_all(shared[valid])
            .buffer(CONTACT_TOLERANCE_M)
            .covers(area)
        ):
            valid[:] = False
    else:
        valid = shapely.area(shared) > 1e-9
    xy, owner = shapely.get_coordinates(shared[valid], return_index=True)
    return xy, j[valid][owner], i[valid][owner]


def face_height(surface, faces, xy):
    triangle = surface.vertices[surface.triangles[faces]]
    return (triangle_weights(triangle[:, :, :2], xy) * triangle[:, :, 2]).sum(axis=1)
