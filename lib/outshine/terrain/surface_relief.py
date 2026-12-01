"""Refine solved terrain while pinning its contacts and exclusion boundaries."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    partition_triangles,
)
from outshine.vegetation.open_cover import mesh_footprint

FOOTPRINT_CLOSE_M = 0.002
CELL_PROBES = np.array([(x, y) for y in range(3) for x in range(3)])
PROBE_PAIRS = np.array(((0, 2), (0, 6), (2, 8), (6, 8), (0, 8), (2, 6)))
PROBE_MIDPOINTS = np.array((1, 3, 5, 7, 4, 4))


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


def lattice_coordinates(step_m, frame):
    if frame is None:
        return np.full(2, step_m), np.zeros(2)
    scale = frame.scale[:2]
    return step_m / scale, -frame.offset(step_m)[:2] / scale


def relief_cuts(area, centre, bounds, step_m, frame, refinement_reaches_m):
    step, phase = lattice_coordinates(step_m, frame)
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


def sample_lattice(probes, offset, step, remaining_levels, displacement, cache):
    # Express every probe on the finest integer lattice so the next level
    # can reuse its parent's corners and edge midpoints.
    keys = list(map(tuple, probes << remaining_levels))
    values = np.fromiter((cache.get(key, np.nan) for key in keys), dtype=float)
    missing = np.flatnonzero(np.isnan(values))
    if len(missing):
        measured = displacement(probes[missing] * step + offset)
        values[missing] = measured
        cache.update(zip((keys[index] for index in missing), measured, strict=True))
    return values


def adaptive_relief_cuts(area, centre, bounds, step_m, frame, displacement, projection):
    """Cut world-aligned cells where the sampled height changes warrant it."""
    focal, altitude_m, tolerance, levels = projection
    step, phase = lattice_coordinates(step_m, frame)
    cuts = grid_cuts(area, bounds, step, phase)
    lo, hi = (bounds - phase) / step
    cells = np.stack(np.meshgrid(
        *(np.arange(int(np.floor(a)), int(np.ceil(b))) for a, b in zip(lo, hi, strict=True))
    ), axis=-1).reshape(-1, 2)
    shapely.prepare(area)
    measured = {}
    for level in range(levels):
        lower = cells * step + phase
        upper = lower + step
        touches = shapely.intersects(area, shapely.box(*lower.T, *upper.T))
        cells, lower, upper = cells[touches], lower[touches], upper[touches]
        if not len(cells):
            break
        probes, inverse = np.unique(
            (2 * cells[:, None] + CELL_PROBES).reshape(-1, 2), axis=0, return_inverse=True,
        )
        heights = sample_lattice(probes, phase, step / 2, levels - level - 1, displacement, measured)
        heights = heights[inverse.reshape(-1, len(CELL_PROBES))]
        expected = heights[:, PROBE_PAIRS].mean(axis=2)
        residual = np.abs(heights[:, PROBE_MIDPOINTS] - expected).max(axis=1)
        middle = (lower + upper) / 2
        distance = np.maximum(0, np.linalg.norm(middle - centre, axis=1) - np.linalg.norm(step) / 2)
        screen = residual * focal / np.maximum(0.7, np.hypot(distance, 0.5 * altitude_m))
        active = screen > tolerance
        if not active.any():
            break
        west, south = lower[active].T
        east, north = upper[active].T
        x, y = middle[active].T
        horizontal = np.stack((np.column_stack((west, y)), np.column_stack((east, y))), axis=1)
        vertical = np.stack((np.column_stack((x, south)), np.column_stack((x, north))), axis=1)
        cuts.extend(shapely.intersection(shapely.linestrings(np.vstack((horizontal, vertical))), area))
        cells = (2 * cells[active, None] + CELL_PROBES[[0, 1, 3, 4]]).reshape(-1, 2)
        step = step / 2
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
    adaptive_projection=None,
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

    bounds = np.stack((lo, hi))
    if adaptive_projection is None:
        cuts = relief_cuts(area, centre, bounds, step_m, frame, refinement_reaches_m)
    else:
        def measure(xy):
            heights = sample(xy)
            used = np.isfinite(heights) & shapely.intersects_xy(area, *xy.T)
            relief = np.zeros(len(xy))
            relief[used] = displacement(np.column_stack((xy[used], heights[used])), boundary, sample)
            return relief

        cuts = adaptive_relief_cuts(area, centre, bounds, step_m, frame, measure, adaptive_projection)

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
