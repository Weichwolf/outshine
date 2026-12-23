"""Bounded envelope queries over fixed XY samples."""

import numpy as np
import shapely
from scipy.sparse import csc_array


class PointGrid:
    """Store points in contiguous columns of grid cells."""

    def __init__(self, xy, *, minimum=0, target_cells=0):
        self.xy = xy
        self._tree = None
        self.side = min(int(np.sqrt(max(len(xy), target_cells))), 1024) if len(xy) >= max(1, minimum) else 0
        if self.side:
            # Reduce contiguous axes once. Separate X and Y also avoid
            # materializing an interleaved pair of cells for every point.
            x, y = xy.T.copy()
            self.origin = np.array([x.min(), y.min()])
            self.maximum = np.array([x.max(), y.max()])
            span = self.maximum - self.origin
            self.scale = self.side / np.maximum(span, 1e-6)
            i, j = self._cells(x, y)
            keys = i * self.side + j
            if 32768 <= len(keys) < 1 << 31:
                # One cell per point. Converting columns to rows counts
                # points per cell and preserves input order in linear time.
                # The grid has at most 2**20 cells.
                columns = np.arange(len(keys) + 1, dtype=np.int32)
                cells = csc_array(
                    (np.ones(len(keys), dtype=bool), keys.astype(np.int32), columns),
                    shape=(self.side**2, len(keys)),
                ).tocsr()
                self.order, self.offsets = cells.indices, cells.indptr
            else:
                self.order = keys.argsort(kind="stable")
                self.offsets = np.empty(self.side**2 + 1, dtype=np.intp)
                self.offsets[0] = 0
                np.bincount(keys, minlength=self.side**2).cumsum(out=self.offsets[1:])

    @property
    def tree(self):
        if self._tree is None:
            self._tree = shapely.STRtree(shapely.points(self.xy))
        return self._tree

    def _cells(self, x, y):
        i = (x - self.origin[0]) * self.scale[0]
        j = (y - self.origin[1]) * self.scale[1]
        return (np.clip(i, 0, self.side - 1).astype(np.intp),
                np.clip(j, 0, self.side - 1).astype(np.intp))

    def cell(self, points):
        return self._cells(*points.T)

    def pairs(self, lower, upper, *, segments=None):
        """Expand one contiguous range per column, bounding both temporary arrays."""
        budget = 1 << 19
        if not self.side or not np.isfinite(lower).all() or not np.isfinite(upper).all():
            return None
        # Clamping an external box to a crowded edge can exhaust the pair
        # budget even when the whole box lies outside the stand.
        x, y = lower.T
        u, v = upper.T
        outside = (x > self.maximum[0]) | (u < self.origin[0])
        outside |= (y > self.maximum[1]) | (v < self.origin[1])
        if outside.all():
            return np.empty(0, dtype=np.intp), np.empty(0, dtype=np.intp)
        a, b = self.cell(lower)
        c, d = self.cell(upper)
        widths = c - a + 1
        widths[outside] = 0
        if widths.sum() > budget:
            return None
        owners = np.repeat(np.arange(len(a)), widths)
        columns = np.arange(len(owners)) + (a + widths - widths.cumsum())[owners]
        base = columns * self.side
        bottom, top = b[owners], d[owners]
        if segments is not None:
            self._narrow_columns(segments, columns, owners, bottom, top, widths, d - b)
        starts = self.offsets[base + bottom]
        sizes = self.offsets[base + top + 1] - starts
        if sizes.sum() > budget:
            return None
        rows = np.repeat(owners, sizes)
        hits = self.order[np.arange(len(rows)) + np.repeat(starts + sizes - sizes.cumsum(), sizes)]
        # Gather each axis directly, including for strided XYZ views. Avoid
        # building an interleaved XY matrix for the two interval tests.
        x, y = self.xy.T
        x, y = x[hits], y[hits]
        inside = (x >= lower[rows, 0]) & (x <= upper[rows, 0])
        inside &= (y >= lower[rows, 1]) & (y <= upper[rows, 1])
        return rows[inside], hits[inside]

    def _narrow_columns(self, segments, columns, owners, bottom, top, widths, heights):
        """Limit long diagonal searches to the padded segment in each column."""
        start, end, pad = segments
        diagonal = (widths > 4) & (heights > 4) & (start[:, 0] != end[:, 0])
        use = diagonal[owners]
        if not use.any():
            return
        rows = owners[use]
        first = start[rows]
        delta = end[rows] - first
        margin = pad[rows]
        column = columns[use]

        # A stem in this column can reach the axis beyond either side by
        # at most the margin. Linear interpolation bounds all intermediate Y.
        def ordinate(edge):
            t = np.clip((edge - first[:, 0]) / delta[:, 0], 0, 1)
            return first[:, 1] + t * delta[:, 1]

        left = ordinate(self.origin[0] + column / self.scale[0] - margin)
        right = ordinate(self.origin[0] + (column + 1) / self.scale[0] + margin)
        south = (np.minimum(left, right) - margin - self.origin[1]) * self.scale[1]
        north = (np.maximum(left, right) + margin - self.origin[1]) * self.scale[1]
        # Keep a guard cell at each end for rounding at grid boundaries.
        bottom[use] = np.clip(np.floor(south) - 1, bottom[use], top[use])
        top[use] = np.clip(np.floor(north) + 1, bottom[use], top[use])


def rectangle_coverage(size, lower, upper):
    """Mark half-open cell rectangles with two prefix sums, regardless of their span."""
    grid = np.zeros(np.asarray(size) + 1, dtype=np.int32)
    x, y = lower.T
    u, v = upper.T
    np.add.at(grid, (x, y), 1)
    np.add.at(grid, (u, v), 1)
    np.add.at(grid, (x, v), -1)
    np.add.at(grid, (u, y), -1)
    for axis in (0, 1):
        grid.cumsum(axis=axis, out=grid)
    return grid[:-1, :-1] > 0


def _edge_boxes(cells, adjacent):
    """Enclose long diagonals with short runs of cell rectangles."""
    a, b = cells[:-1][adjacent], cells[1:][adjacent]
    lower, upper = np.minimum(a, b), np.maximum(a, b)
    span = upper - lower
    long = span.min(axis=1) >= 4
    if not long.any():
        return lower, upper + 1
    # Interpolate integer cell origins. Each actual endpoint lies less
    # than one cell above its origin on each axis, as does every convex
    # combination. Round outwards without reconstructing world positions.
    steps = span[long].max(axis=1) // 3
    if steps.sum() > 1 << 19:
        return lower, upper + 1
    owner = np.repeat(np.arange(len(steps)), steps)
    first = np.arange(len(owner)) - (steps.cumsum() - steps)[owner]
    delta = (b[long] - a[long])[owner]
    count = steps[owner, None]
    start = a[long][owner] * count + first[:, None] * delta
    stop = start + delta
    lo = np.minimum(start, stop) // count
    hi = (np.maximum(start, stop) + count - 1) // count
    return np.concatenate((lower[~long], lo)), np.concatenate((upper[~long], hi)) + 1


class PolygonGrid:
    """Share a polygon test only across runs certified free of boundary segments."""

    def __init__(self, area):
        self.area = area
        self.table = None

    def _cells(self, xy):
        # Clamp exterior coordinates into the outermost cells. These extend
        # to infinity and cannot contain interior points unless marked.
        x, y = xy.T
        return (
            np.clip((x - self.origin[0]) * self.scale[0], 0, self.side - 1).astype(np.int32),
            np.clip((y - self.origin[1]) * self.scale[1], 0, self.side - 1).astype(np.int32),
        )

    def _build(self):
        if not isinstance(self.area, (shapely.Polygon, shapely.MultiPolygon)):
            return
        count = shapely.get_num_coordinates(self.area)
        if not 128 <= count <= 1 << 20:
            return
        self.origin, end = np.asarray(self.area.bounds).reshape(2, 2)
        span = end - self.origin
        if not np.all(np.isfinite(span) & (span > 1e-9)):
            return
        self.side = 512
        self.scale = self.side / span
        vertices, rings = shapely.get_coordinates(shapely.get_parts(self.area.boundary), return_index=True)
        if not np.isfinite(vertices).all():
            return
        cells = np.column_stack(self._cells(vertices))
        adjacent = rings[:-1] == rings[1:]
        lower, upper = _edge_boxes(cells, adjacent)
        boundary = rectangle_coverage((self.side, self.side), lower, upper)

        # Every unmarked run lies on one side of every shell and hole.
        # Query its first cell once. Only boundary cells need per-point tests.
        starts = ~boundary
        starts[:, 1:] &= boundary[:, :-1]
        x, y = np.nonzero(starts)
        centres = self.origin + (np.column_stack((x, y)) + 0.5) / self.scale
        if not np.array_equal(self._cells(centres), (x, y)):
            return
        shapely.prepare(self.area)
        inside = shapely.contains_xy(self.area, *centres.T)
        values = np.r_[np.int8(0), np.where(inside, 1, -1).astype(np.int8)]
        table = values[starts.cumsum(dtype=np.int32)].reshape(boundary.shape)
        table[boundary] = 0
        self.table = table

    def test(self, xy, *, strict=False):
        predicate = shapely.contains_xy if strict else shapely.intersects_xy
        # Smaller follow-up batches can reuse a grid built for a full cohort.
        minimum = 65536 if self.table is None else 8192
        if len(xy) < minimum or not np.isfinite(xy).all():
            return predicate(self.area, *xy.T)
        if self.table is None:
            self._build()
        if self.table is None:
            return predicate(self.area, *xy.T)
        state = self.table[self._cells(xy)]
        result = state > 0
        rows = np.flatnonzero(state == 0)
        if len(rows):
            result[rows] = predicate(self.area, *xy[rows].T)
        return result
