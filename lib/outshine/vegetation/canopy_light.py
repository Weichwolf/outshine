"""Growing-season light available below the generated crowns."""

import numpy as np
import shapely
from scipy.spatial import cKDTree

from outshine.water.shore_grade import smoothstep

CROWN_LIGHT_RADIUS = 3.0
STAND_LIGHT_BLEND_M = 320.0


def grass_light_response(openness):
    shoots = smoothstep(np.clip((openness - 0.13) / 0.69, 0, 1))
    turf = smoothstep(np.clip((openness - 0.07) / 0.65, 0, 1))
    return shoots, turf


def crown_light_depth(offset, overhead):
    edge = smoothstep(np.clip(2 * (CROWN_LIGHT_RADIUS - offset), 0, 1))
    return overhead * edge / (1 + offset**2)**2


def mean_canopy_transmission(density, radius, height, leaf_depth):
    """Average the crown light kernel over a randomly distributed stand."""
    offset = np.linspace(0, CROWN_LIGHT_RADIUS, 65)
    overhead = leaf_depth * radius**2 / (radius**2 + height**2)
    loss = -np.expm1(-crown_light_depth(offset, overhead))
    effective_area = 2 * np.pi * height**2 * np.trapezoid(offset * loss, offset)
    return np.exp(-density * effective_area)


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

    @property
    def reach(self):
        return CROWN_LIGHT_RADIUS * max((h.max() for _, h, _ in self.stands), default=0.)

    def __call__(self, xy):
        optical_depth = np.zeros(len(xy))
        for trees, height, overhead in self.stands:
            reach = CROWN_LIGHT_RADIUS * height.max()
            lower, upper = trees.mins - reach, trees.maxes + reach
            nearby = np.flatnonzero(((xy >= lower) & (xy <= upper)).all(axis=1))
            for start in range(0, len(nearby), 2048):
                rows = nearby[start:start + 2048]
                pairs = cKDTree(xy[rows]).sparse_distance_matrix(trees, reach, output_type="coo_matrix")
                offset = pairs.data / height[pairs.col]
                # Projected solid angle and receiver cosine both decay off-axis.
                depth = crown_light_depth(offset, overhead[pairs.col])
                optical_depth[rows] += np.bincount(pairs.row, weights=depth, minlength=len(rows))
        return np.exp(-optical_depth)


class StandGroundLight:
    """One growing-season light field for plant placement and material cover."""

    def __init__(self, crowns, coverage, establishment, stocked_transmission):
        self.crowns = crowns
        self.establishment = establishment
        self.stocked_transmission = stocked_transmission
        self.coverage = coverage.buffer(-crowns.reach) if crowns.reach else coverage
        self.interior = self.coverage.buffer(-STAND_LIGHT_BLEND_M)
        self.boundary = self.coverage.boundary
        shapely.prepare(self.coverage)
        shapely.prepare(self.interior)

    def __call__(self, xy):
        result = np.empty(len(xy))
        exact = shapely.intersects_xy(self.interior, *xy.T)
        if exact.any():
            result[exact] = self.crowns(xy[exact])
        estimated = ~exact
        if estimated.any():
            points = xy[estimated]
            light = self.stocked_transmission ** self.establishment(points)
            overlap = shapely.intersects_xy(self.coverage, *points.T)
            if overlap.any():
                fringe = points[overlap]
                distance = shapely.distance(self.boundary, shapely.points(fringe))
                weight = smoothstep(np.clip(distance / STAND_LIGHT_BLEND_M, 0, 1))
                light[overlap] += weight * (self.crowns(fringe) - light[overlap])
            result[estimated] = light
        return result
