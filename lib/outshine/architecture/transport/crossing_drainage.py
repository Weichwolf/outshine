"""Keep established spill paths open while fitting a crossing corridor."""

import numpy as np
import shapely
from scipy.sparse import csr_matrix, vstack

from outshine.geometry.surface_overlay import triangle_weights


def constrain_drainage(mesh, grid, system, rhs, scale, outlets, *, correction_only=False):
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
