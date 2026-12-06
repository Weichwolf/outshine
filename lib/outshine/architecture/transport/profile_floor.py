import numpy as np
import shapely
from scipy.sparse import csr_matrix


def pack_profile_floor(matrix, floor):
    """Keep the affine clearance envelope of each longitudinal station pair."""
    if not len(floor):
        return matrix, floor
    rows = matrix.tocsr(copy=True)
    rows.sum_duplicates()
    rows.eliminate_zeros()
    rows.sort_indices()
    sizes = np.diff(rows.indptr)
    if not np.all((sizes == 1) | (sizes == 2)) or not np.isfinite(floor).all():
        return matrix, floor
    start = rows.indptr[:-1]
    paired = sizes == 2
    panel = rows.indices[start]
    if np.any(rows.indices[start[paired] + 1] != panel[paired] + 1):
        return matrix, floor
    scale = np.add.reduceat(rows.data, start)
    if not np.all(np.isfinite(scale) & (scale > 0)):
        return matrix, floor
    along = np.zeros(len(floor))
    along[paired] = rows.data[start[paired] + 1] / scale[paired]
    order = np.argsort(panel, kind="stable")
    panels, group = np.unique(panel[order], return_inverse=True)
    # Any line dominating the hull vertices also dominates every interior witness.
    regions = shapely.convex_hull(
        shapely.multipoints(np.c_[along, floor / scale][order], indices=group)
    )
    coordinates, owners = shapely.get_coordinates(regions, return_index=True)
    vertices = np.unique(np.c_[panels[owners], coordinates], axis=0)
    near = vertices[:, 0].astype(int)
    far = np.minimum(near + 1, rows.shape[1] - 1)
    fraction = vertices[:, 1]
    n = len(vertices)
    packed = csr_matrix(
        (np.r_[1 - fraction, fraction], (np.tile(np.arange(n), 2), np.r_[near, far])),
        shape=(n, rows.shape[1]),
    )
    packed.eliminate_zeros()
    return packed, vertices[:, 2]
