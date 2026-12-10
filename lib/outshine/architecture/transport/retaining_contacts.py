"""Shared pavement and terrain profiles for exposed retaining faces."""

import numpy as np
import shapely

from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .surface import _orient_surface, _sorted_boundary


def _knots(edges, points, owners):
    start = edges[owners, 0, :2]
    course = edges[owners, 1, :2] - start
    fraction = np.sum((points - start) * course, axis=1) / np.sum(course**2, axis=1)
    return np.c_[owners, np.clip(fraction, 0.0, 1.0)]


def split_retaining_edges(edges, terrain, allowed=None):
    xy = edges[:, :, :2]
    trace = shapely.linestrings(xy)
    owner, native = terrain.query(trace, "intersects")
    points, index = shapely.get_coordinates(
        shapely.intersection(trace[owner], terrain.geometries[native]),
        return_index=True,
    )
    markers = [_knots(edges, points, owner[index])]
    if allowed is not None:
        portals, split = shapely.get_coordinates(
            shapely.intersection(trace, allowed.boundary), return_index=True
        )
        markers.append(_knots(edges, portals, split))
    markers.append(
        np.c_[np.repeat(np.arange(len(trace)), 2), np.tile([0.0, 1.0], len(trace))]
    )
    nodes = np.unique(np.concatenate(markers).round(10), axis=0)
    start, stop = nodes[:-1], nodes[1:]
    same_edge = start[:, 0] == stop[:, 0]
    slices = np.stack((start[same_edge, 1], stop[same_edge, 1]), axis=1)
    sides = edges[start[same_edge, 0].astype(int)]
    segments = sides[:, :1] + slices[:, :, None] * np.diff(sides, axis=1)
    if allowed is not None:
        midpoints = shapely.points(segments[:, :, :2].mean(axis=1))
        segments = segments[shapely.covers(allowed, midpoints)]
    return segments


def retaining_heights(edges, terrain_height):
    midpoints = edges[:, :, :2].mean(axis=1)
    depths = terrain_height(midpoints)
    heights = terrain_height(edges[:, :, :2].reshape(-1, 2)).reshape(-1, 2).copy()
    if not np.isfinite(depths).all() or not np.isfinite(heights).all():
        return None
    if np.any(abs(heights.mean(axis=1) - depths) > CONTACT_TOLERANCE_M):
        return None
    dz = edges[:, :, 2] - heights
    matched = abs(dz) <= CONTACT_TOLERANCE_M
    heights[matched] = edges[:, :, 2][matched]
    changed = (dz[:, 0] * dz[:, 1] < 0) & ~matched.any(axis=1)
    crossing = edges[changed]
    difference = dz[changed]
    ratio = (difference[:, 0] / (difference[:, 0] - difference[:, 1]))[:, None]
    midpoint = crossing[:, 0] + ratio * (crossing[:, 1] - crossing[:, 0])
    elevations = heights[changed]
    return (
        np.concatenate(
            (
                edges[~changed],
                np.stack((crossing[:, 0], midpoint), axis=1),
                np.stack((midpoint, crossing[:, 1]), axis=1),
            )
        ),
        np.concatenate(
            (
                heights[~changed],
                np.c_[elevations[:, 0], midpoint[:, 2]],
                np.c_[midpoint[:, 2], elevations[:, 1]],
            )
        ),
    )


def retaining_surface_contacts(pavement, allowed, index, heights):
    faces = _orient_surface(pavement.vertices, pavement.triangles)
    edges = pavement.vertices[_sorted_boundary(faces)]
    in_scope = shapely.intersects(shapely.linestrings(edges[:, :, :2]), allowed)
    edges = split_retaining_edges(edges[in_scope], index, allowed)
    return retaining_heights(edges, heights)


def pavement_retaining_contacts(pavement, ground, allowed):
    """Pair paved boundary segments with continuous, allowed native support."""
    panels = shapely.polygons(ground.vertices[ground.triangles, :2])
    sampler = SurfaceSampler(ground, xy_tolerance_m=CONTACT_TOLERANCE_M)
    return retaining_surface_contacts(
        pavement, allowed, shapely.STRtree(panels), sampler.partition_heights
    )
