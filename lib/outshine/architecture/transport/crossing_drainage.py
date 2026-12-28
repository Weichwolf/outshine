"""Keep established spill paths open while fitting a crossing corridor."""

import numpy as np
import shapely
from scipy.sparse import csr_matrix, hstack, vstack

from outshine.geometry.surface_overlay import triangle_weights
from outshine.terrain.mesh_drainage import floor_drainage

from .heights import grade_linprog as linprog


def constrain_drainage(
    mesh, grid, system, rhs, scale, outlets, *, correction_only=False
):
    index = shapely.STRtree(grid)
    rows, limits = [], []
    for outlet in outlets:
        pairs = index.query(shapely.points(outlet.points), "intersects")
        selected, first = np.unique(pairs[0], return_index=True)
        nodes = mesh.triangles[pairs[1, first]]
        xyz = mesh.vertices[nodes]
        weights = triangle_weights(xyz[..., :2], outlet.points[selected])
        heights = outlet.heights.copy()
        # A correction grid has no native elevations. Its coefficients
        # change the surveyed floor at each sample along the old spill path.
        if not correction_only:
            heights[selected] = np.einsum("ij,ij->i", weights, xyz[..., 2])
        matrix = csr_matrix(
            (weights.ravel(), (np.repeat(selected, 3), nodes.ravel())),
            shape=(len(heights), system.shape[1]),
        )
        # Express each spill height relative to the fitted floor of its basin.
        floor = matrix[[0] * len(heights)]
        rows.append(matrix - floor)
        limits.append(outlet.depth_m + heights[0] - heights)
    return (
        vstack((system, *rows), format="csc"),
        np.concatenate((rhs, *limits)),
        np.r_[scale, np.ones(sum(len(limit) for limit in limits))],
    )


def drain_walk(mesh, change, pinned, outlets, system, rhs, limit, options):
    """Maximize the weakest fall along a spill forest without deepening cuts."""
    v = mesh.vertices.copy()
    v[:, 2] += change
    flood = floor_drainage(v, mesh.triangles, outlets)
    if not flood.sinks or (flood.receivers < 0).any():
        return change
    rows = np.flatnonzero(flood.receivers != np.arange(len(v)))
    downstream = flood.receivers[rows]
    # Flow can cross a fixed level section on its way to an outlet. A
    # strictly positive fall there would prevent grading the entire walk.
    flat = pinned[rows] & pinned[downstream] & (v[rows, 2] == v[downstream, 2])
    rows, downstream = rows[~flat], downstream[~flat]
    if not len(rows):
        return change
    # One downstream edge per vertex certifies a route to a real gate.
    # A fixed uphill contact may make this particular forest infeasible.
    flow = csr_matrix(
        (
            np.tile([-1.0, 1.0], len(rows)),
            (np.repeat(np.arange(len(rows)), 2), np.c_[rows, downstream].ravel()),
        ),
        shape=(len(rows), len(v)),
    )
    length = np.linalg.norm(v[rows, :2] - v[downstream, :2], axis=1)
    free = np.flatnonzero(~pinned)
    matrix = vstack((system[:, free], flow[:, free]))
    column = np.r_[np.zeros(len(rhs)), length]
    z = mesh.vertices[:, 2]
    fit = linprog(
        np.r_[np.zeros(len(free)), -1.0],
        A_ub=hstack((matrix, column[:, None]), format="csc"),
        b_ub=np.r_[rhs, z[rows] - z[downstream]],
        bounds=[(-limit, limit)] * len(free) + [(0, None)],
        method="highs-ipm",
        options=options,
    )
    if not fit.success:
        return change
    result = np.zeros_like(change)
    result[free] = fit.x[:-1]
    level = z + result
    if np.any(level[rows] <= level[downstream]):
        return change
    return result
