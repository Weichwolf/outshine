"""Bounded envelope queries over fixed XY samples."""

import numpy as np
import shapely


class PointGrid:
    """Store points in contiguous columns of grid cells."""

    def __init__(self, xy, *, minimum=0):
        self.xy = xy
        self._tree = None
        self.side = min(int(np.sqrt(len(xy))), 1024) if len(xy) >= minimum else 0
        if self.side:
            self.origin = xy.min(axis=0)
            self.scale = self.side / np.maximum(np.ptp(xy, axis=0), 1e-6)
            i, j = self.cell(xy)
            keys = i * self.side + j
            self.order = keys.argsort(kind="stable")
            self.offsets = np.empty(self.side**2 + 1, dtype=np.intp)
            self.offsets[0] = 0
            np.bincount(keys, minlength=self.side**2).cumsum(out=self.offsets[1:])

    @property
    def tree(self):
        if self._tree is None:
            self._tree = shapely.STRtree(shapely.points(self.xy))
        return self._tree

    def cell(self, points):
        return np.clip((points - self.origin) * self.scale, 0, self.side - 1).astype(np.intp).T

    def pairs(self, lower, upper):
        """Expand one contiguous range per column, bounding both temporary arrays."""
        budget = 1 << 19
        if not self.side or not np.isfinite(lower).all() or not np.isfinite(upper).all():
            return None
        a, b = self.cell(lower)
        c, d = self.cell(upper)
        widths = c - a + 1
        if widths.sum() > budget:
            return None
        owners = np.repeat(np.arange(len(a)), widths)
        columns = np.arange(len(owners)) + (a + widths - widths.cumsum())[owners]
        base = columns * self.side
        starts = self.offsets[base + b[owners]]
        sizes = self.offsets[base + d[owners] + 1] - starts
        if sizes.sum() > budget:
            return None
        rows = np.repeat(owners, sizes)
        hits = self.order[np.arange(len(rows)) + np.repeat(starts + sizes - sizes.cumsum(), sizes)]
        x, y = self.xy[hits].T
        inside = (x >= lower[rows, 0]) & (x <= upper[rows, 0])
        inside &= (y >= lower[rows, 1]) & (y <= upper[rows, 1])
        return rows[inside], hits[inside]
