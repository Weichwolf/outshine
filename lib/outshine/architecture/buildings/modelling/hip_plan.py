"""Metric roof inputs, limits and immutable products shared by hip solvers."""

import math
from dataclasses import dataclass

import numpy as np
import shapely

from .scope import scalar


class SkeletonBudgetExceeded(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class SkeletonLimits:
    vertices: int = 256
    nodes: int = 1024
    python_events: int = 4096
    seconds: float = 2.

    def __post_init__(self):
        if any(type(value) is not int or value <= 0 for value in (self.vertices, self.nodes)):
            raise ValueError('Skeleton capacities must be positive integers')
        if type(self.python_events) is not int or self.python_events < 0:
            raise ValueError('Skeleton event capacity must be a nonnegative integer')
        seconds = scalar(self.seconds)
        if seconds <= 0:
            raise ValueError('Skeleton cooperative deadline must be positive seconds')

@dataclass(frozen=True, slots=True)
class HipFacet:
    node_indices: tuple[int, ...]
    boundary: tuple[int, int]
    gradient: tuple[float, float]
    intercept_m: float
    polygon: object


@dataclass(frozen=True, slots=True)
class HipPlan:
    """Local plane coordinates plus origin; distances are wavefront travel in metres.

    Arrays are immutable bytes-backed values. Facet polygons and coefficients
    use positions relative to origin. Lifted vertices use the input plane's XY
    and a third coordinate along its normal; callers own the world-plane frame.
    """
    origin: tuple[float, float]
    footprint: object
    positions_m: object
    distances_m: object
    facets: tuple[HipFacet, ...]
    method: str
    events: int | None
    maximum_refinement_m: float
    fallback_reason: str | None = None

    def factor(self, value, mode='byAngle'):
        value = scalar(value)
        if mode not in ('byAngle', 'byHeight') or value <= 0:
            raise ValueError('Hip roofs require a positive byAngle/byHeight value')
        if mode == 'byAngle' and not 1e-10 <= value < 90:
            raise ValueError('Hip angle must be in [1e-10,90) degrees')
        return value/self.distances_m.max() if mode == 'byHeight' else math.tan(math.radians(value))

    def lifted_vertices(self, value, mode='byAngle'):
        factor = self.factor(value, mode)
        return np.c_[self.positions_m+np.asarray(self.origin), self.distances_m*factor]


def immutable_array(values):
    array = np.ascontiguousarray(values, dtype=np.float64)
    return np.frombuffer(array.tobytes(), dtype=np.float64).reshape(array.shape)


def input_data(polygon, limits):
    if not isinstance(polygon, shapely.Polygon) or polygon.is_empty or not polygon.is_valid or polygon.has_z:
        raise ValueError('Hip planning requires one valid nonempty XY polygon')
    original = shapely.orient_polygons(polygon)
    rings = [np.asarray(ring.coords)[:-1] for ring in (original.exterior, *original.interiors)]
    if not all(np.isfinite(ring).all() for ring in rings):
        raise ValueError('Hip input is nonfinite')
    if sum(map(len, rings)) > limits.vertices:
        raise SkeletonBudgetExceeded('Hip input exceeds the vertex budget')
    origin = rings[0][0].copy(); rings = [ring-origin for ring in rings]
    local = shapely.Polygon(rings[0], rings[1:])
    if local.area <= 1e-10:
        raise ValueError('Hip footprint has no usable area')
    boundaries = {}
    for number, ring in enumerate(rings):
        for index, (a, b) in enumerate(zip(ring, np.roll(ring, -1, axis=0), strict=True)):
            edge = b-a; length = np.linalg.norm(edge)
            if length <= 1e-10:
                raise ValueError('Hip boundary has a zero-length edge')
            gradient = np.array([-edge[1], edge[0]])/length
            boundaries[frozenset((tuple(a), tuple(b)))] = ((number, index), gradient, -float(a@gradient))
    return origin, local, rings, boundaries
