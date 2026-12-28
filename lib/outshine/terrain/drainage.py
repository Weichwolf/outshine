"""Lowest spill elevations on a sampled ground surface."""

from dataclasses import dataclass
from heapq import heapify, heappop, heappush

import numpy as np
import shapely

from outshine.geometry.sampling import SURFACE_QUERY_LIMIT
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

NEIGHBOURS = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))


@dataclass(frozen=True, slots=True)
class DrainagePath:
    points: np.ndarray
    heights: np.ndarray
    depth_m: float


def spill_elevations(height, *, rise_per_cell_m=0.0, receivers=None):
    """Flood from the perimeter, preserving row-major ties for traced paths."""
    elevations = np.asarray(height, dtype=float)
    rows, columns = elevations.shape
    # A closed border lets every cell use the same flat neighbour offsets.
    stride = columns + 2
    terrain = np.full((rows + 2, stride), np.inf)
    terrain[1:-1, 1:-1] = elevations
    opened = np.isfinite(terrain)
    terrain[~opened] = np.inf
    unvisited = opened.copy()
    unvisited[[1, rows], :] = False
    unvisited[:, [1, columns]] = False
    levels = memoryview(terrain.ravel())
    pending = [(levels[i], i) for i in np.flatnonzero(opened & ~unvisited).tolist()]
    heapify(pending)
    remaining = memoryview(unvisited.ravel())
    ground = memoryview(opened.ravel())
    steps = [(dr * stride + dc, dr * stride, dc) for dr, dc in NEIGHBOURS]
    # At zero rise a depression reached from the lowest outlet can be
    # filled at that level without ordering its cells in the heap.
    bulk = receivers is None and rise_per_cell_m == 0
    basin = []
    while pending or basin:
        if basin:
            cell = basin.pop()
            z = levels[cell]
        else:
            z, cell = heappop(pending)
        threshold = z + rise_per_cell_m
        for step, vertical, horizontal in steps:
            other = cell + step
            if not remaining[other]:
                continue
            if not (ground[cell + vertical] or ground[cell + horizontal]):
                continue
            remaining[other] = False
            if receivers is not None:
                y, x = divmod(other, stride)
                row, column = divmod(cell, stride)
                receivers[y - 1, x - 1] = (row - 1) * columns + column - 1
            level = levels[other] = max(levels[other], threshold)
            if bulk and level == z:
                basin.append(other)
            else:
                heappush(pending, (level, other))
    terrain[unvisited] = np.inf
    return terrain[1:-1, 1:-1]


def _drainage_grid(area, pitch_m, margin_m, max_samples):
    lower, upper = np.asarray(area.bounds).reshape(2, 2)
    lower = lower - margin_m
    columns, rows = np.ceil((upper + margin_m - lower) / pitch_m).astype(int) + 1
    frame = None
    if columns * rows > max_samples:
        hull = area.convex_hull
        anchor = shapely.get_coordinates(hull.centroid)[0]
        coordinates = shapely.get_coordinates(hull)
        scale = np.ptp(coordinates, axis=0).max()
        if scale == 0:
            return None
        normalized = shapely.transform(
            hull.simplify(CONTACT_TOLERANCE_M), lambda xy: (xy - anchor) / scale
        )
        orientation = shapely.minimum_rotated_rectangle(normalized)
        corners = shapely.get_coordinates(orientation)
        if len(corners) != 5:
            return None
        origin = anchor + corners[0] * scale
        edges = np.diff(corners, axis=0)
        lengths = np.linalg.norm(edges, axis=1)
        longest = int(np.argmax(lengths))
        along = edges[longest] / lengths[longest]
        frame = np.stack((along, along[::-1] * [-1, 1]))
        projected = (coordinates - origin) @ frame.T
        lower = projected.min(axis=0) - margin_m
        upper = projected.max(axis=0) + margin_m
        columns, rows = np.ceil((upper - lower) / pitch_m).astype(int) + 1
        if columns * rows > max_samples:
            return None
    x, y = np.meshgrid(
        lower[0] + np.arange(columns) * pitch_m, lower[1] + np.arange(rows) * pitch_m
    )
    if frame is None:
        return x, y
    return (
        origin[0] + x * frame[0, 0] + y * frame[1, 0],
        origin[1] + x * frame[0, 1] + y * frame[1, 1],
    )


def _refine_spill(
    sample, grid, obstacles, blocked, new, spill, change, limit, margin, budget
):
    """Test a finer route from suspect cells to known spill levels outside."""
    rows, cols = np.where(change > limit)
    if not len(rows):
        return
    start = np.maximum([rows.min() - margin, cols.min() - margin], 0)
    stop = np.minimum(
        [rows.max() + margin, cols.max() + margin], np.subtract(spill.shape, 1)
    )
    shape = 2 * (stop - start) + 1
    if shape.min() < 3 or np.prod(shape) > budget:
        return
    i, j = start
    origin = grid[i, j]
    basis = (grid[[i + 1, i], [j, j + 1]] - origin) / 2
    points = origin + np.indices(shape).reshape(2, -1).T @ basis
    heights = np.empty(len(points))
    for first in range(0, len(points), SURFACE_QUERY_LIMIT):
        batch = slice(first, first + SURFACE_QUERY_LIMIT)
        heights[batch] = sample(points[batch])
    x, y = points.T
    sealed = shapely.intersects_xy(obstacles, x, y) | shapely.intersects_xy(
        blocked, x, y
    )
    heights[sealed | ~np.isfinite(heights)] = np.inf
    fine = heights.reshape(shape)
    window = np.s_[i : stop[0] + 1, j : stop[1] + 1]
    fine[::2, ::2] = np.where(np.isfinite(spill[window]), new[window], np.inf)
    # The local window must not create a new outlet. Keep the original
    # pier clearance and allow escape only over a known downstream path.
    boundary = np.zeros_like(fine, dtype=bool)
    boundary[[0, -1], :] = boundary[:, [0, -1]] = True
    fine[boundary] = np.inf
    rim = boundary[::2, ::2]
    fine[::2, ::2][rim] = spill[window][rim]
    local = 2 * (rows - i), 2 * (cols - j)
    depth = spill_elevations(fine)[local] - new[rows, cols]
    # Absolute new depth bounds the increase even if the old cell was dry.
    change[rows, cols] = np.minimum(change[rows, cols], depth)


def _compare_drainage(
    before,
    after,
    area,
    obstacles,
    pitch_m,
    margin_m,
    max_samples,
    *,
    trace=False,
    added_barriers=None,
    refine_above_m=None,
):
    grid = _drainage_grid(area, pitch_m, margin_m, max_samples)
    if grid is None:
        return None
    x, y = grid
    xy = np.column_stack((x.ravel(), y.ravel()))
    exterior = ~shapely.intersects_xy(obstacles, x, y)
    edited = exterior & shapely.intersects_xy(area, x, y)
    heights = np.empty((2, len(xy)))
    for values, sample in zip(heights, (before, after), strict=True):
        for start in range(0, len(xy), SURFACE_QUERY_LIMIT):
            batch = slice(start, start + SURFACE_QUERY_LIMIT)
            values[batch] = sample(xy[batch])
    old, new = heights.reshape((2, *x.shape))
    old_covered, new_covered = np.isfinite(old), np.isfinite(new)
    if np.any(edited & (old_covered != new_covered)):
        return None
    covered = exterior & old_covered & new_covered
    receivers = np.full(old.shape, -1, dtype=np.int32) if trace else None
    previous = spill_elevations(np.where(covered, old, np.inf), receivers=receivers)
    if added_barriers is not None:
        # Do not mask the original flow path when introducing supports.
        blocked = added_barriers.buffer(pitch_m / np.sqrt(2))
        covered &= ~shapely.intersects_xy(blocked, x, y)
    proposed = spill_elevations(np.where(covered, new, np.inf))
    draining = covered & np.isfinite(previous) & np.isfinite(proposed)
    if added_barriers is not None and np.any(
        covered & np.isfinite(previous) & ~draining
    ):
        return None
    if not np.any(draining & edited) or np.any(edited & covered & ~draining):
        return None
    depth_change = np.zeros_like(old)
    depth_change[draining] = (proposed[draining] - new[draining]) - (
        previous[draining] - old[draining]
    )
    if added_barriers is not None and refine_above_m is not None:
        _refine_spill(
            after,
            xy.reshape(*x.shape, 2),
            obstacles,
            blocked,
            new,
            proposed,
            depth_change,
            refine_above_m,
            int(np.ceil(margin_m / pitch_m)),
            max_samples - x.size,
        )
    return (
        xy.reshape(*x.shape, 2),
        old,
        new,
        covered,
        edited,
        previous,
        receivers,
        depth_change,
    )


def added_ponding_depth(
    before,
    after,
    area,
    obstacles,
    *,
    pitch_m,
    margin_m,
    max_samples,
    added_barriers=None,
    refine_above_m=None,
):
    """Compare spill depths on common samples with an open window perimeter."""
    if area.is_empty:
        return 0.0
    result = _compare_drainage(
        before,
        after,
        area,
        obstacles,
        pitch_m,
        margin_m,
        max_samples,
        added_barriers=added_barriers,
        refine_above_m=refine_above_m,
    )
    return None if result is None else float(result[-1].max(initial=0))


def retained_drainage_outlet(
    before,
    after,
    area,
    obstacles,
    *,
    pitch_m,
    margin_m,
    max_samples,
    maximum_depth_change,
):
    """Constrain the least-changed old outlet for the deepest new obstruction."""
    if area.is_empty:
        return None
    survey = _compare_drainage(
        before, after, area, obstacles, pitch_m, margin_m, max_samples
    )
    if survey is None:
        return None
    xy, old, new, covered, edited, previous, _, depth_change = survey
    source = np.unravel_index(depth_change.argmax(), depth_change.shape)
    if depth_change[source] <= maximum_depth_change:
        return None
    level = previous[source] + new[source] - old[source] + maximum_depth_change
    level -= 4 * CONTACT_TOLERANCE_M
    passable = covered & (old <= level) & (edited | (new <= level))
    if not passable[source]:
        return None
    rows, columns = old.shape
    pending = [(0.0, 0, *source)]
    costs = {source: (0.0, 0)}
    parent = {}
    while pending:
        change, distance, row, column = heappop(pending)
        here = row, column
        if costs[here] != (change, distance):
            continue
        if row in (0, rows - 1) or column in (0, columns - 1):
            path = [here]
            while path[-1] != source:
                path.append(parent[path[-1]])
            cells = tuple(np.asarray(path).T)
            return xy[cells][edited[cells]], level
        for dr, dc in NEIGHBOURS:
            there = row + dr, column + dc
            if not passable[there] or (
                dr
                and dc
                and not (covered[row + dr, column] or covered[row, column + dc])
            ):
                continue
            cost = (change + max(0.0, new[there] - level), distance + 1)
            if cost < costs.get(there, (np.inf, 0)):
                costs[there] = cost
                parent[there] = here
                heappush(pending, (*cost, *there))
    return None


def retained_drainage_paths(
    before,
    after,
    area,
    obstacles,
    *,
    pitch_m,
    margin_m,
    max_samples,
    maximum_depth_change,
):
    if area.is_empty:
        return ()
    survey = _compare_drainage(
        before, after, area, obstacles, pitch_m, margin_m, max_samples, trace=True
    )
    if survey is None:
        return ()
    xy, old, _, _, _, spill, receivers, depth = survey
    coordinates = xy.reshape(-1, 2)
    elevations = old.ravel()
    receivers = receivers.ravel()
    depth = depth.ravel()
    excess = np.flatnonzero(depth > maximum_depth_change)
    spill = spill.ravel()
    remaining = max_samples
    paths = []
    for pit in excess[np.argsort(-depth[excess], kind="stable")]:
        chain = [pit]
        while receivers[chain[-1]] >= 0 and len(chain) < remaining:
            chain.append(receivers[chain[-1]])
        if receivers[chain[-1]] >= 0:
            break
        cap = (
            spill[pit]
            - elevations[pit]
            + maximum_depth_change
            - 4 * CONTACT_TOLERANCE_M
        )
        paths.append(DrainagePath(coordinates[chain], elevations[chain], cap))
        remaining -= len(chain)
        if remaining == 0:
            break
    return tuple(paths)


def drainage_guide(height):
    """Fill internal pits to the lowest open outlet before routing runoff."""
    return spill_elevations(height, rise_per_cell_m=1e-5)


def contributing_area(height, pitch):
    """Accumulate grid-cell area along the steepest downhill connection."""
    height = np.asarray(height, dtype=float)
    north, east = height.shape
    padded = np.pad(height, 1, constant_values=np.inf)
    receivers = np.full(height.shape, -1, dtype=np.int32)
    grade = np.zeros_like(height)
    cells = np.arange(height.size, dtype=np.int32).reshape(height.shape)
    for dr, dc in NEIGHBOURS:
        adjacent = padded[1 + dr : 1 + dr + north, 1 + dc : 1 + dc + east]
        slope = (height - adjacent) / np.hypot(dr * pitch[1], dc * pitch[0])
        steeper = slope > grade
        receivers[steeper] = cells[steeper] + dr * east + dc
        grade[steeper] = slope[steeper]
    receivers = receivers.ravel()
    area = np.full(height.size, np.prod(pitch))
    for cell in np.argsort(height.ravel())[::-1]:
        downstream = receivers[cell]
        if downstream >= 0:
            area[downstream] += area[cell]
    return area.reshape(height.shape)
