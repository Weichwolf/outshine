"""Refine solved terrain while pinning its contacts and exclusion boundaries."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    partition_triangles,
)
from outshine.vegetation.open_cover import mesh_footprint

FOOTPRINT_CLOSE_M = 0.002


def grid_cuts(area, bounds, step, phase):
    lo, hi = bounds
    cuts = []
    for axis in (0, 1):
        start, stop = np.ceil((bounds[:, axis] - phase[axis]) / step[axis]).astype(int)
        positions = np.arange(start, stop) * step[axis] + phase[axis]
        lines = np.broadcast_to([lo, hi], (len(positions), 2, 2)).copy()
        lines[:, :, axis] = positions[:, None]
        cuts.extend(shapely.intersection(shapely.linestrings(lines), area))
    return cuts


def relief_cuts(area, centre, bounds, step_m, frame, refinement_reaches_m):
    scale = np.ones(2) if frame is None else frame.scale[:2]
    phase = np.zeros(2) if frame is None else -frame.offset(step_m)[:2] / scale
    step = step_m / scale
    cuts = grid_cuts(area, bounds, step, phase)
    for reach in refinement_reaches_m:
        window = centre + np.array([[-reach], [reach]])
        coarse_cells = (window - phase) / step
        limits = np.stack((np.floor(coarse_cells[0]), np.ceil(coarse_cells[1])))
        bounds = limits * step + phase
        area = area.intersection(shapely.box(*bounds.ravel()))
        if area.is_empty:
            break
        step /= 2
        cuts.extend(grid_cuts(area, bounds, step, phase))
    return cuts


def refine_surface_relief(
    mesh,
    centre,
    displacement,
    *,
    reach_m,
    step_m,
    clearance_m,
    reserve=None,
    exclusion=None,
    habitat=None,
    frame=None,
    refinement_reaches_m=(),
    reference_ground=None,
):
    """Apply a metric displacement while preserving existing support boundaries."""
    original, faces = np.asarray(mesh[0], dtype=float), np.asarray(mesh[1], dtype=int)
    if not len(faces):
        return mesh
    corners = original[faces, :2]
    lo, hi = centre - reach_m, centre + reach_m
    limit = shapely.box(*lo, *hi)
    if habitat is not None:
        limit = limit.intersection(habitat)
        if limit.is_empty:
            return mesh
        bounds = np.asarray(limit.bounds).reshape(2, 2)
        lo, hi = bounds[0], bounds[1]
    near = np.all(corners.max(axis=1) >= lo, axis=1) & np.all(
        corners.min(axis=1) <= hi, axis=1
    )
    if not near.any():
        return mesh
    support = (original, faces[near]) if reference_ground is None else reference_ground
    # A non-conforming parent edge can leave a sliver far narrower than the
    # sampled relief. It is not a trail or a bank.
    footprint = (
        mesh_footprint(support).buffer(FOOTPRINT_CLOSE_M).buffer(-FOOTPRINT_CLOSE_M)
    )
    if reserve is not None:
        footprint = footprint.difference(mesh_footprint(reserve))
    if exclusion is not None:
        footprint = footprint.difference(exclusion)
    boundary = footprint.boundary
    area = footprint.buffer(-clearance_m, quad_segs=4).intersection(limit)
    if area.is_empty:
        return mesh
    sample = indexed_surface_elevations(support)

    cuts = relief_cuts(
        area, centre, np.stack((lo, hi)), step_m, frame, refinement_reaches_m,
    )

    vertices, triangles = [original], [faces[~near]]
    size = len(original)
    changed = False
    for detailed, points, indices in partition_triangles(
        original,
        faces[near],
        np.zeros(near.sum(), dtype=int),
        (False, True),
        {1: area},
        breaks=cuts,
    ):
        if detailed:
            used, local = np.unique(indices, return_inverse=True)
            points = points[used].copy()
            relief = displacement(points, boundary, sample)
            changed |= bool(relief.any())
            points[:, 2] += relief
            indices = local.reshape(indices.shape)
        if points is original:
            triangles.append(indices)
        else:
            vertices.append(points)
            triangles.append(indices + size)
            size += len(points)
    if changed:
        return np.concatenate(vertices), np.concatenate(triangles)
    return mesh
