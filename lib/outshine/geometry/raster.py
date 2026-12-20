"""Inclusive geometry intersections on sorted, rectilinear sample grids."""

import numpy as np
import shapely


def _scan_cells(geometry, x, y):
    """Fill runs between boundary crossings on a sorted sample grid."""
    if np.any(x[1:] == x[:-1]):
        return None
    rings = shapely.get_rings(shapely.get_parts(geometry))
    xy, owner = shapely.get_coordinates(rings, return_index=True)
    edges = np.flatnonzero(owner[1:] == owner[:-1])
    a, b = xy[edges], xy[edges + 1]
    start, stop = y.searchsorted(np.sort([a[:, 1], b[:, 1]], axis=0))
    counts = stop - start
    total = counts.sum()
    if total > min(1 << 20, len(x) * len(y) // 4):
        return None
    # Half-open row intervals exclude horizontal edges.
    edge = np.repeat(np.arange(len(edges)), counts)
    row = np.arange(total) + (stop - counts.cumsum())[edge]
    u, v = a[edge], b[edge]
    cross = u[:, 0] + (y[row] - u[:, 1]) / (v[:, 1] - u[:, 1]) * (v[:, 0] - u[:, 0])
    col = x.searchsorted(cross)
    flags = np.zeros((len(y), len(x) + 1), dtype=np.uint8)
    np.bitwise_xor.at(flags, (row, col), 1)
    np.bitwise_xor.accumulate(flags, axis=1, out=flags)
    selected = flags[:, :-1].view(bool)

    # GEOS decides inclusive boundaries and numerically ambiguous crossings.
    check = np.isin(y, xy[:, 1])
    tolerance = 32 * np.finfo(float).eps * max(1, np.abs(xy).max())
    for near in (col - 1, col):
        error = abs(x[near.clip(0, len(x) - 1)] - cross)
        tied = (error <= tolerance) & (near >= 0) & (near < len(x))
        if tied.any():
            iy, ix = row[tied], near[tied]
            selected[iy, ix] = shapely.intersects_xy(geometry, x[ix], y[iy])
    if check.any():
        selected[check] = shapely.intersects_xy(geometry, x[None], y[check, None])
    return selected


def paint_cells(labels, x, y, geometry, code):
    """Overwrite samples inside or on the geometry, leaving all others intact."""
    if geometry.is_empty:
        return
    west, south, east, north = geometry.bounds
    left, right = x.searchsorted(west), x.searchsorted(east, side="right")
    bottom, top = y.searchsorted(south), y.searchsorted(north, side="right")
    if right <= left or top <= bottom:
        return
    target = labels[bottom:top, left:right]
    if (
        isinstance(geometry, shapely.Polygon) and shapely.get_num_coordinates(geometry) == 5
        and geometry.equals(geometry.envelope)
    ):
        target[:] = code
        return
    shapely.prepare(geometry)
    xs, ys = x[left:right], y[bottom:top]
    selected = None
    if (
        target.size >= 32768 and isinstance(geometry, (shapely.Polygon, shapely.MultiPolygon))
        and shapely.get_num_coordinates(geometry) < target.size // 4 and geometry.is_valid
    ):
        selected = _scan_cells(geometry, xs, ys)
    if selected is None:
        selected = shapely.intersects_xy(geometry, xs[None], ys[:, None])
    target[selected] = code
