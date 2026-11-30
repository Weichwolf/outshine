"""Evaluate two triangulated height surfaces on their common refinement."""

import numpy as np
import shapely


def triangle_weights(triangles, points):
    a, b, c = triangles.transpose(1, 0, 2)
    u, v, world = b - a, c - a, points - a
    cross = lambda x, y: x[:, 0] * y[:, 1] - x[:, 1] * y[:, 0]
    det = cross(u, v)
    beta, gamma = cross(world, v) / det, cross(u, world) / det
    return np.c_[1 - beta - gamma, beta, gamma]


def surface_overlay(surface, other, area):
    first = shapely.polygons(surface.vertices[surface.triangles, :2])
    second = shapely.polygons(other.vertices[other.triangles, :2])
    i, j = shapely.STRtree(first).query(second, "intersects")
    shared = shapely.intersection(shapely.intersection(second[i], first[j]), area)
    valid = shapely.area(shared) > 1e-9
    xy, owner = shapely.get_coordinates(shared[valid], return_index=True)
    return xy, j[valid][owner], i[valid][owner]


def face_height(surface, faces, xy):
    triangle = surface.vertices[surface.triangles[faces]]
    return (triangle_weights(triangle[:, :, :2], xy) * triangle[:, :, 2]).sum(axis=1)
