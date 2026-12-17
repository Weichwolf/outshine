"""Shared pavement and terrain profiles for exposed retaining faces."""

import numpy as np
import shapely

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M, face_height

from .surface import _orient_surface, _sorted_boundary


def _knots(edges, points, owners):
    start = edges[owners, 0, :2]
    course = edges[owners, 1, :2] - start
    fraction = np.sum((points - start) * course, axis=1) / np.sum(course**2, axis=1)
    return np.c_[owners, np.clip(fraction, 0.0, 1.0)]


def _outward(points):
    tangent = points[:, 1] - points[:, 0]
    return tangent[:, ::-1] * [1, -1] / np.linalg.norm(tangent, axis=1)[:, None]


def split_retaining_edges(edges, terrain, allowed=None, *, outside_offset=0.0):
    return _sections(edges, terrain, allowed, outside_offset)[0]


def _sections(edges, terrain, allowed, outside_offset):
    xy = edges[:, :, :2]
    trace = shapely.linestrings(xy)
    support = (
        shapely.linestrings(xy + outside_offset * _outward(xy)[:, None])
        if outside_offset
        else trace
    )
    owner, native = terrain.query(support, "intersects")
    points, index = shapely.get_coordinates(
        shapely.intersection(support[owner], terrain.geometries[native]),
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
    owners = start[same_edge, 0].astype(int)
    sides = edges[owners]
    segments = sides[:, :1] + slices[:, :, None] * np.diff(sides, axis=1)
    if allowed is not None:
        midpoints = shapely.points(segments[:, :, :2].mean(axis=1))
        keep = shapely.covers(allowed, midpoints)
        segments, owners = segments[keep], owners[keep]
    return segments, owners


def retaining_heights(edges, terrain_height):
    midpoints = edges[:, :, :2].mean(axis=1)
    depths = terrain_height(midpoints)
    heights = terrain_height(edges[:, :, :2].reshape(-1, 2)).reshape(-1, 2).copy()
    if not np.isfinite(depths).all() or not np.isfinite(heights).all():
        return None
    if np.any(abs(heights.mean(axis=1) - depths) > CONTACT_TOLERANCE_M):
        return None
    return _retaining_panels(edges, heights)


def _retaining_panels(edges, heights):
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
    """Pair the oriented rim with ground on the exterior of the pavement."""
    faces = _orient_surface(pavement.vertices, pavement.triangles)
    edges = pavement.vertices[_sorted_boundary(faces)]
    edges = edges[shapely.intersects(shapely.linestrings(edges[:, :, :2]), allowed)]
    panels = shapely.polygons(ground.vertices[ground.triangles, :2])
    return retaining_ground_contacts(edges, ground, shapely.STRtree(panels), allowed)


def retaining_ground_contacts(edges, ground, index, allowed=None):
    length = np.linalg.norm(edges[:, 1, :2] - edges[:, 0, :2], axis=1)
    edges = edges[length > CONTACT_TOLERANCE_M]
    offset = 4 * CONTACT_TOLERANCE_M
    sections, owners = _sections(edges, index, allowed, 0.0)
    sections, owners, heights, valid = _seat_ground_edges(
        sections, owners, ground, index, offset
    )
    if valid.all():
        return _retaining_panels(sections, heights)

    # At an existing wall the opposite bank can have different knots.
    # Retry whole affected edges so both partitions never cover the same span.
    retry = np.zeros(len(edges), dtype=bool)
    retry[owners[~valid]] = True
    keep = ~retry[owners]
    exterior, source = _sections(edges[retry], index, allowed, offset)
    exterior, source, levels, valid = _seat_ground_edges(
        exterior, source, ground, index, offset
    )
    if not valid.all() or len(np.unique(source)) != retry.sum():
        return None
    return _retaining_panels(
        np.concatenate((sections[keep], exterior)),
        np.concatenate((heights[keep], levels)),
    )


def _seat_ground_edges(edges, owners, ground, index, offset):
    length = np.linalg.norm(edges[:, 1, :2] - edges[:, 0, :2], axis=1)
    keep = length > CONTACT_TOLERANCE_M
    edges = edges[keep]
    points = edges[:, :, :2]
    witness = shapely.points(points.mean(axis=1) + offset * _outward(points))
    edge, face = index.query(witness, "dwithin", CONTACT_TOLERANCE_M)
    covers = shapely.dwithin(
        index.geometries[face, None],
        shapely.points(points[edge]),
        offset,
    ).all(axis=1)
    edge, face = edge[covers], face[covers]
    heights = face_height(ground, face.repeat(2), points[edge].reshape(-1, 2)).reshape(
        -1, 2
    )
    low = np.full((len(edges), 2), np.inf)
    high = np.full_like(low, -np.inf)
    np.minimum.at(low, edge, heights)
    np.maximum.at(high, edge, heights)
    valid = np.isfinite(low).all(axis=1) & ((high - low) <= CONTACT_TOLERANCE_M).all(
        axis=1
    )
    low[valid] = (low[valid] + high[valid]) / 2
    return edges, owners[keep], low, valid
