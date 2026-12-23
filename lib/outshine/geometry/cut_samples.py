"""Packed cut faces with known triangulations."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.point_grid import PointGrid


def _scan(rings):
    """Match the midpoint of the GEOS interior scan line on a single span."""
    # Close each ring once so adjacent views share the edge endpoints.
    closed = np.empty((2, rings.shape[1] + 1, len(rings)), dtype=rings.dtype)
    closed[:, :-1] = rings.transpose(2, 1, 0)
    closed[:, -1] = closed[:, 0]
    x, y = closed[:, :-1]
    xx, yy = closed[:, 1:]
    mid = (y.max(axis=0) + y.min(axis=0)) / 2
    lo = np.where(y <= mid, y, -np.inf).max(axis=0)
    hi = np.where(y > mid, y, np.inf).min(axis=0)
    h = (lo + hi) / 2
    below = closed[1] < h
    cross = below[:-1] != below[1:]
    with np.errstate(divide="ignore", invalid="ignore"):
        cut = x + (h - y) / ((yy - y) / (xx - x))
    start = np.where(cross, cut, np.inf).min(axis=0)
    end = np.where(cross, cut, -np.inf).max(axis=0)
    result = np.column_stack(((start + end) / 2, h))
    narrow = ~((start < end) & (lo < h) & (h < hi))
    if len(y) >= 4:
        # A concavity can split the scan line. Let GEOS choose the widest span.
        narrow |= cross.sum(axis=0) != 2
    if narrow.any():
        result[narrow] = shapely.get_coordinates(shapely.point_on_surface(shapely.polygons(rings[narrow])))
    return result


def check_islands(batches, witnesses, polygons):
    """Return rings whose envelopes may contain a detached walk to GEOS."""
    order = np.argsort(witnesses[:, 0])
    axis = np.r_[witnesses[order, 0], np.inf]
    ordinates = witnesses[order, 1]
    grid = None
    for i, (heads, rings, pieces) in enumerate(batches):
        x, y = rings.transpose(2, 1, 0).copy()
        left, right = x.min(axis=0), x.max(axis=0)
        first = np.searchsorted(axis, left)
        hits = np.flatnonzero(axis[first] <= right)
        if not len(hits):
            continue
        low, high = y.min(axis=0)[hits], y.max(axis=0)[hits]
        start = first[hits]
        # Expand only the closed X intervals that contain a witness.
        # Wide or coincident intervals can exhaust the pair budget, in
        # which case the grid also limits the search along Y.
        width = np.searchsorted(axis, right[hits], side="right") - start
        keep = np.ones(len(heads), dtype=bool)
        if width.sum() <= 1 << 19:
            rows = np.repeat(np.arange(len(hits)), width)
            indices = np.arange(len(rows)) + (start + width - width.cumsum())[rows]
            values = ordinates[indices]
            inside = (low[rows] <= values) & (values <= high[rows])
            keep[hits[rows[inside]]] = False
        else:
            if grid is None:
                grid = PointGrid(witnesses)
            pairs = grid.pairs(np.column_stack((left[hits], low)), np.column_stack((right[hits], high)))
            keep[hits if pairs is None else hits[pairs[0]]] = False
        if not keep.all():
            polygons[heads[~keep]] = shapely.polygons(rings[~keep])
            rows = np.flatnonzero(keep)
            batches[i] = heads[rows], rings.take(rows, axis=0), pieces.take(rows, axis=0)


@dataclass
class CutSamples:
    """Store contiguous triangles for packed cells and polygons for all other rows."""

    points: np.ndarray
    polygons: np.ndarray
    triangles: np.ndarray
    counts: np.ndarray
    starts: np.ndarray

    @classmethod
    def assemble(cls, batches, active, polygons):
        rows = active.cumsum() - 1
        shapes = polygons[active]
        points = np.empty((len(shapes), 2))
        counts = np.zeros(len(shapes), dtype=np.intp)
        starts = np.zeros(len(shapes), dtype=np.intp)
        offset = 0
        buffers = []
        for heads, rings, pieces in batches:
            if not len(heads):
                continue
            index = rows[heads]
            points[index] = _scan(rings)
            counts[index] = pieces.shape[1]
            starts[index] = offset + np.arange(len(heads)) * pieces.shape[1]
            buffers.append(pieces.reshape(-1, 3, 2))
            offset += len(buffers[-1])
        triangles = np.concatenate(buffers) if buffers else np.empty((0, 3, 2))
        other = counts == 0
        points[other] = shapely.get_coordinates(shapely.point_on_surface(shapes[other]))
        return cls(points, shapes, triangles, counts, starts)

    def triangulate(self, rows, triangulate):
        if rows is None:
            rows = np.arange(len(self.counts))
        counts = self.counts[rows]
        other = counts == 0
        if other.all():
            return triangulate(self.polygons[rows])
        extra = None
        if other.any():
            extra, parents = triangulate(self.polygons[rows[other]])
            counts[other] = np.bincount(parents, minlength=other.sum())
        owner = np.repeat(np.arange(len(rows)), counts)
        # Gather packed triangles directly into output order. Slots for
        # general polygons are filled by the triangulator below.
        offset = self.starts[rows] - (counts.cumsum() - counts)
        source = np.arange(len(owner)) + offset[owner]
        if extra is None:
            return self.triangles.take(source, axis=0), owner
        missing = other[owner]
        source[missing] = 0
        xy = self.triangles.take(source, axis=0)
        xy[missing] = extra
        return xy, owner
