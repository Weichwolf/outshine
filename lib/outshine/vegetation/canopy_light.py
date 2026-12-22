"""Growing-season light available below the generated crowns."""

from contextvars import ContextVar
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import scipy
import shapely
from scipy.spatial import cKDTree

from outshine.geometry.geodesy import ecef
from outshine.geometry.partition_cache import cache_digest
from outshine.vegetation.site_cache import reuse_ground_light
from outshine.water.shore_grade import smoothstep

CROWN_LIGHT_RADIUS = 3.0
STAND_LIGHT_BLEND_M = 320.0


def grass_light_response(openness):
    shoots = smoothstep(np.clip((openness - 0.13) / 0.69, 0, 1))
    turf = smoothstep(np.clip((openness - 0.07) / 0.65, 0, 1))
    return shoots, turf


def canopy_litter_cover(openness):
    """Fraction of rootable soil covered by retained tree litter."""
    # Use the persistent crown field as a deposition prior. A gap can collect
    # litter from neighbouring crowns in proportion to their contribution.
    return 1 - np.square(openness)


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


# A renderer can supply an optical depth kernel for the duration of a view.
canopy_depth_kernel = ContextVar("canopy_depth_kernel", default=None)


@dataclass(eq=False)
class CrownLightStand:
    """Metric XY or ECEF positions in metres, height in metres and dimensionless overhead depth."""

    positions: np.ndarray
    height: np.ndarray
    overhead: np.ndarray

    @cached_property
    def tree(self):
        return cKDTree(self.positions)


class CanopyLight:
    """Approximate hemispherical irradiance with bounded crown contributions."""

    def __init__(self, crowns, *, frame=None, cache=None):
        self.frame = frame
        self.stands = []
        for xy, radius, height, leaf_depth in crowns:
            if not len(xy):
                continue
            radius, height, leaf_depth = (
                np.broadcast_to(value, (len(xy),)) for value in (radius, height, leaf_depth)
            )
            height = np.maximum(height, 0.5)
            overhead = leaf_depth * radius**2 / (radius**2 + height**2)
            positions = np.ascontiguousarray(self.metric_positions(xy), dtype=np.float64)
            if cache is not None and frame is None:
                positions = positions.copy()
            self.stands.append(CrownLightStand(positions, height, overhead))
        self.cache = cache
        if cache is not None:
            recipe = ("ground-light-v1", CROWN_LIGHT_RADIUS, np.__version__, scipy.__version__)
            self._stand_key = cache_digest(repr(recipe).encode())
            for stand in self.stands:
                for values in (stand.positions, stand.height, stand.overhead):
                    self._stand_key.update(repr((values.dtype.str, values.shape)).encode())
                    self._stand_key.update(np.ascontiguousarray(values))

    @property
    def stand_key(self):
        # The same stand can be queried inside and outside a render. A
        # different summation order can change the last bits of transmission.
        key = self._stand_key.copy()
        kernel = canopy_depth_kernel.get()
        if kernel is not None:
            key.update(kernel.revision.encode())
        return key

    def metric_positions(self, xy):
        if self.frame is None:
            return xy
        lon, lat = (xy / self.frame.metres + [self.frame.lon, self.frame.lat]).T
        return ecef(lat, (lon + 180) % 360 - 180, 0)

    @property
    def reach(self):
        return CROWN_LIGHT_RADIUS * max((stand.height.max() for stand in self.stands), default=0.)

    def __call__(self, xy):
        xy = self.metric_positions(xy)
        if self.cache is not None and self.stands:
            return reuse_ground_light(self.cache, self.stand_key, xy, self._transmission)
        return self._transmission(xy)

    def _transmission(self, xy):
        optical_depth = np.zeros(len(xy))
        kernel = canopy_depth_kernel.get()
        for stand in self.stands:
            if kernel is not None:
                contribution = kernel(stand, xy)
                if contribution is not None:
                    optical_depth += contribution
                    continue
            trees, height, overhead = stand.tree, stand.height, stand.overhead
            reach = CROWN_LIGHT_RADIUS * height.max()
            lower, upper = trees.mins - reach, trees.maxes + reach
            nearby = np.flatnonzero(((xy >= lower) & (xy <= upper)).all(axis=1))
            for start in range(0, len(nearby), 2048):
                rows = nearby[start:start + 2048]
                # Each receiver tree serves just one query. Split its bounds
                # at sliding midpoints, keeping the crown traversal unchanged.
                receivers = cKDTree(xy[rows], balanced_tree=False, compact_nodes=False)
                pairs = receivers.sparse_distance_matrix(trees, reach, output_type="ndarray")
                offset = pairs["v"] / height[pairs["j"]]
                # Projected solid angle and receiver cosine both decay off-axis.
                depth = crown_light_depth(offset, overhead[pairs["j"]])
                optical_depth[rows] += np.bincount(pairs["i"], weights=depth, minlength=len(rows))
        return np.exp(-optical_depth)


class StandGroundLight:
    """One growing-season light field for plant placement and material cover."""

    def __init__(self, crowns, source_coverage, establishment, stocked_transmission):
        self.crowns = crowns
        self.establishment = establishment
        self.stocked_transmission = stocked_transmission
        self.coverage = source_coverage.buffer(-crowns.reach) if crowns.reach else source_coverage
        self.interior = self.coverage.buffer(-STAND_LIGHT_BLEND_M)
        self.boundary = self.coverage.boundary
        shapely.prepare(self.coverage)
        shapely.prepare(self.interior)

    def expected(self, xy):
        """Integrated stand transmission when individual crown gaps are unresolved."""
        return self.stocked_transmission ** self.establishment(xy)

    def __call__(self, xy):
        result = np.empty(len(xy))
        exact = shapely.intersects_xy(self.interior, *xy.T)
        if exact.any():
            result[exact] = self.crowns(xy[exact])
        estimated = ~exact
        if estimated.any():
            points = xy[estimated]
            light = self.expected(points)
            overlap = shapely.intersects_xy(self.coverage, *points.T)
            if overlap.any():
                fringe = points[overlap]
                distance = shapely.distance(self.boundary, shapely.points(fringe))
                weight = smoothstep(np.clip(distance / STAND_LIGHT_BLEND_M, 0, 1))
                light[overlap] += weight * (self.crowns(fringe) - light[overlap])
            result[estimated] = light
        return result
