"""Growing-season light available below the generated crowns."""

import numpy as np
from scipy.spatial import cKDTree

from outshine.water.shore_grade import smoothstep


def grass_light_response(openness):
    shoots = smoothstep(np.clip((openness - 0.13) / 0.69, 0, 1))
    turf = smoothstep(np.clip((openness - 0.07) / 0.65, 0, 1))
    return shoots, turf


class CanopyLight:
    """Approximate hemispherical irradiance with bounded crown contributions."""

    def __init__(self, crowns):
        self.stands = []
        for xy, radius, height, leaf_depth in crowns:
            if not len(xy):
                continue
            radius, height, leaf_depth = (
                np.broadcast_to(value, (len(xy),)) for value in (radius, height, leaf_depth)
            )
            height = np.maximum(height, 0.5)
            overhead = leaf_depth * radius**2 / (radius**2 + height**2)
            self.stands.append((cKDTree(xy), height, overhead))

    def __call__(self, xy):
        optical_depth = np.zeros(len(xy))
        for trees, height, overhead in self.stands:
            reach = 3 * height.max()
            lower, upper = trees.mins - reach, trees.maxes + reach
            nearby = np.flatnonzero(((xy >= lower) & (xy <= upper)).all(axis=1))
            for start in range(0, len(nearby), 2048):
                rows = nearby[start:start + 2048]
                pairs = cKDTree(xy[rows]).sparse_distance_matrix(trees, reach, output_type="coo_matrix")
                offset = pairs.data / height[pairs.col]
                edge = smoothstep(np.clip(2 * (3 - offset), 0, 1))
                # Projected solid angle and receiver cosine both decay off-axis.
                depth = overhead[pairs.col] * edge / (1 + offset**2)**2
                optical_depth[rows] += np.bincount(pairs.row, weights=depth, minlength=len(rows))
        return np.exp(-optical_depth)
