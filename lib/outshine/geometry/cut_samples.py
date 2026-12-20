"""Convex cut faces that need neither GEOS point objects nor triangulation."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.point_grid import PointGrid


def _scan(rings):
    """Match the midpoint of the GEOS interior scan line on a convex ring."""
    x, y = rings.transpose(2, 1, 0).copy()
    mid = (y.max(axis=0) + y.min(axis=0)) / 2
    lo = np.where(y <= mid, y, -np.inf).max(axis=0)
    hi = np.where(y > mid, y, np.inf).min(axis=0)
    h = (lo + hi) / 2
    xx, yy = np.roll(x, -1, axis=0), np.roll(y, -1, axis=0)
    cross = (y < h) != (yy < h)
    with np.errstate(divide="ignore", invalid="ignore"):
        cut = x + (h - y) / ((yy - y) / (xx - x))
    start = np.where(cross, cut, np.inf).min(axis=0)
    end = np.where(cross, cut, -np.inf).max(axis=0)
    result = np.column_stack(((start + end) / 2, h))
    narrow = ~((start < end) & (lo < h) & (h < hi))
    if narrow.any():
        result[narrow] = shapely.get_coordinates(shapely.point_on_surface(shapely.polygons(rings[narrow])))
    return result


def check_islands(batches, witnesses, polygons):
    """Return rings whose envelopes may contain a detached walk to GEOS."""
    grid = PointGrid(witnesses)
    for i, (heads, rings, diagonal) in enumerate(batches):
        x, y = rings.transpose(2, 1, 0)
        low = np.column_stack((x.min(axis=0), y.min(axis=0)))
        high = np.column_stack((x.max(axis=0), y.max(axis=0)))
        pairs = grid.pairs(low, high)
        keep = np.zeros(len(heads), dtype=bool)
        if pairs is not None:
            keep[:] = True
            keep[pairs[0]] = False
        if not keep.all():
            polygons[heads[~keep]] = shapely.polygons(rings[~keep])
            batches[i] = heads[keep], rings[keep], diagonal[keep]


@dataclass
class CutSamples:
    """Store one or two triangles per convex cell and polygons for all other rows."""

    points: np.ndarray
    polygons: np.ndarray
    triangles: np.ndarray
    counts: np.ndarray

    @classmethod
    def assemble(cls, batches, active, polygons):
        rows = active.cumsum() - 1
        shapes = polygons[active]
        points = np.empty((len(shapes), 2))
        triangles = np.empty((len(shapes), 2, 3, 2))
        counts = np.zeros(len(shapes), dtype=np.intp)
        for heads, rings, diagonal in batches:
            if not len(heads):
                continue
            index = rows[heads]
            points[index] = _scan(rings)
            counts[index] = rings.shape[1] - 2
            if rings.shape[1] == 3:
                triangles[index, 0] = rings[:, [0, 2, 1]]
            else:
                for mask, order in ((diagonal, [0, 2, 1, 2, 0, 3]), (~diagonal, [3, 2, 1, 1, 0, 3])):
                    triangles[index[mask]] = rings[mask][:, order].reshape(-1, 2, 3, 2)
        other = counts == 0
        points[other] = shapely.get_coordinates(shapely.point_on_surface(shapes[other]))
        return cls(points, shapes, triangles, counts)

    def triangulate(self, rows, triangulate):
        if rows is None:
            rows = np.arange(len(self.counts))
        counts = self.counts[rows]
        other = counts == 0
        extra, parents = triangulate(self.polygons[rows[other]])
        counts[other] = np.bincount(parents, minlength=other.sum())
        owner = np.repeat(np.arange(len(rows)), counts)
        xy = np.empty((len(owner), 3, 2))
        slots = np.flatnonzero(~other[owner])
        offset = slots - (counts.cumsum() - counts)[owner[slots]]
        xy[slots] = self.triangles[rows[owner[slots]], offset]
        xy[other[owner]] = extra
        return xy, owner
