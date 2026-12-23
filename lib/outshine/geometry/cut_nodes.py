"""Snap-round noded terrain and footprint lines on a common XY grid."""

from contextlib import nullcontext
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from itertools import pairwise

import numpy as np
import shapely

from outshine.geometry.segment_crossings import bounded_pairs, segment_grid


def _cross(a, b):
    return a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]


def _same(a, b):
    return (a[:, 0] == b[:, 0]) & (a[:, 1] == b[:, 1])


def _grid_edges(a, b, count):
    """Identify a planar subset of terrain segments, even on a nonuniform grid."""
    # Only consecutive coordinates can bound a cell. Keep just one diagonal
    # direction so two selected segments can meet only at ends or coincide.
    steps = []
    for start, end in zip(a.T, b.T, strict=True):
        _, rank = np.unique(np.concatenate((start[:count], end[:count])), return_inverse=True)
        steps.append(rank[count:] - rank[:count])
    dx, dy = steps
    grid = np.zeros(len(a), dtype=bool)
    grid[:count] = (abs(dx) <= 1) & (abs(dy) <= 1) & (dx * dy <= 0)
    return grid


def _candidate_pairs(query, a, b, terrain_count):
    grid = _grid_edges(a, b, terrain_count)
    queries = np.flatnonzero(~grid)
    if not len(queries):
        return queries, queries
    # Every other segment still queries the full index, including grid edges.
    pairs = query(queries)
    if pairs is None:
        return None
    i, j = pairs
    i = queries[i]
    once = (i < j) | grid[j]
    # Retain the original operand order for intersections near rounding ties.
    i, j = i[once], j[once]
    i, j = np.minimum(i, j), np.maximum(i, j)
    # Endpoints already contribute their grid squares, including collinear overlaps.
    # Gather individual axes instead of copying two-column rows for every comparison.
    ax, ay = a.T
    bx, by = b.T
    shared = (
        ((ax[i] == ax[j]) & (ay[i] == ay[j])) | ((ax[i] == bx[j]) & (ay[i] == by[j]))
        | ((bx[i] == ax[j]) & (by[i] == ay[j])) | ((bx[i] == bx[j]) & (by[i] == by[j]))
    )
    i, j = i[~shared], j[~shared]
    return i, j


def _crossings(query, a, b, scale, terrain_count, search):
    # The GPU puts the earlier segment first and skips shared ends.
    # Keep the planar subset optimisation for CPU and overloaded grids.
    pairs = search() if search is not None else None
    if pairs is None:
        pairs = _candidate_pairs(query, a, b, terrain_count)
    if pairs is None:
        return None
    i, j = pairs
    if not len(i):
        return np.empty((0, 2))
    direction = b - a
    u, v = direction.take(i, axis=0), direction.take(j, axis=0)
    first = a.take(i, axis=0)
    gap = a.take(j, axis=0) - first
    det = _cross(u, v)
    t, s = _cross(gap, v), _cross(gap, u)
    inside = (t * det > 0) & (s * det > 0) & (abs(t) < abs(det)) & (abs(s) < abs(det))

    # The product of the L1 lengths bounds the product of Euclidean
    # lengths. Only possible near-parallel pairs need the exact threshold.
    ux, uy = u.T
    vx, vy = v.T
    bound = (abs(ux) + abs(uy)) * (abs(vx) + abs(vy))
    check = np.flatnonzero(abs(det) <= 2e-7 * bound)
    uncertain = np.zeros(len(i), dtype=bool)
    if len(check):
        magnitude = np.hypot(ux[check], uy[check]) * np.hypot(vx[check], vy[check])
        near = abs(det[check]) <= 1e-7 * magnitude
        inside[check] &= ~near
        # Parallel axis-aligned edges already supply their snap squares.
        parallel = ((ux[check] == 0) & (vx[check] == 0)) | ((uy[check] == 0) & (vy[check] == 0))
        limit = abs(det[check]) + 1e-12 * np.maximum(1., magnitude)
        uncertain[check] = near & ~parallel & (abs(t[check]) <= limit) & (abs(s[check]) <= limit)
    rows = np.flatnonzero(inside)
    xy = first.take(rows, axis=0) + u.take(rows, axis=0) * (t[rows] / det[rows])[:, None]
    # Inspect the fractional part directly. Half-grid intersections still
    # use GEOS, including ties on the negative side of the origin.
    scaled = xy * scale
    ties = abs(scaled - np.floor(scaled) - 0.5) < 1e-5
    boundary = ties[:, 0] | ties[:, 1]
    uncertain[rows[boundary]] = True
    if not uncertain.any():
        return xy

    def lines(rows):
        return shapely.linestrings(np.stack((a[rows], b[rows]), axis=1))

    hits = shapely.intersection(lines(i[uncertain]), lines(j[uncertain]))
    points = shapely.get_coordinates(hits[shapely.get_type_id(hits) == shapely.GeometryType.POINT])
    return np.concatenate((xy[~boundary], points))


def _pixels(xy, crossings, scale):
    # The snapped coordinates are exact integers. Sort one local key when
    # both spans fit, retaining the two-axis order on wider world windows.
    coords = np.floor(np.concatenate((xy, crossings)) * scale + 0.5)
    x, y = coords.T
    west, south = x.min(), y.min()
    if x.max() - west < 2**32 and y.max() - south < 2**32:
        key = (x - west).astype(np.uint64) << 32
        key |= (y - south).astype(np.uint64)
        order = np.argsort(key)
        first = np.r_[True, np.diff(key[order]) != 0]
    else:
        order = np.lexsort((y, x))
        first = np.r_[True, (np.diff(x[order]) != 0) | (np.diff(y[order]) != 0)]
    inverse = np.empty_like(order)
    inverse[order] = first.cumsum() - 1
    nodes = np.bincount(inverse) > 1
    nodes[inverse[len(xy):]] = True
    return coords[order[first]], inverse[:len(xy)], nodes


def _corner_contact(a, b, splits, pixel, scale):
    """Test a corner tie after noding, in the same scaled frame as snap rounding."""
    # An intersection rounded to double can put a subsegment on the
    # other side of a corner. Test the actual pieces before snapping.
    xy = np.unique(np.vstack((a, splits, b)), axis=0)
    xy = xy[np.argsort((xy - a) @ (b - a))] * scale - pixel
    for p, q in pairwise(xy):
        if (np.minimum(p, q) >= .5).any() or (np.maximum(p, q) < -.5).any():
            continue
        x, y = map(Fraction, p)
        u, v = map(Fraction, q)
        dx, dy = u - x, v - y
        det = dx * y - dy * x
        # The square is closed only on its left and bottom. For an
        # oblique tangent the only included corner is the lower left.
        if 2 * abs(det) < abs(dx) + abs(dy) or 2 * det == dy - dx:
            return True
    return False


def _resolve_corners(query, a, b, edges, pixels, scale):
    # Bound the exceptional work and defer coincident grid lines to GEOS.
    if len(edges) > 32 or np.any(a[edges] == b[edges]):
        return None
    pairs = query(edges)
    if pairs is None or len(pairs[0]) > 4096:
        return None
    rows, other = pairs
    lines = shapely.linestrings(np.stack((a[edges], b[edges]), axis=1))
    cuts = shapely.linestrings(np.stack((a[other], b[other]), axis=1))
    hits = shapely.intersection(lines[rows], cuts)
    points = shapely.get_type_id(hits) == shapely.GeometryType.POINT
    return [
        _corner_contact(a[i], b[i], shapely.get_coordinates(hits[points & (rows == j)]), pixels[j], scale)
        for j, i in enumerate(edges)
    ]


def _contacts(query, a, b, pixels, start, end, scale, search):
    if search is not None:
        pairs = search(pixels, start, end, snap_scale=scale)
        if pairs is not None:
            point, edge, pending = pairs
            if not pending.any():
                return edge, point
            checked = _contact_hits(query, a, b, pixels, edge[pending], point[pending], scale)
            if checked is None:
                return None
            keep = ~pending
            keep[pending] = checked
            return edge[keep], point[keep]

    # Round the query envelope outward. Test each original segment against
    # the square in grid coordinates before routing it through the centre.
    # The index tests only envelopes, so two opposite corners suffice.
    boxes = np.column_stack((pixels - 0.50001, pixels + 0.50001)) / scale
    pairs = query(boxes)
    if pairs is None:
        return None
    point, edge = pairs
    interior = (point != start[edge]) & (point != end[edge])
    edge, point = edge[interior], point[interior]
    hit = _contact_hits(query, a, b, pixels, edge, point, scale)
    return None if hit is None else (edge[hit], point[hit])


def _contact_hits(query, a, b, pixels, edge, point, scale):
    px, py = pixels[:, 0][point], pixels[:, 1][point]
    x, y = a[:, 0][edge] * scale - px, a[:, 1][edge] * scale - py
    u, v = b[:, 0][edge] * scale - px, b[:, 1][edge] * scale - py
    dx, dy = u - x, v - y
    # The only separating axis left after the box test is the segment normal.
    det = abs(dx * y - dy * x)
    reach = 0.5 * (abs(dx) + abs(dy))
    error = 64 * np.finfo(float).eps * (abs(dx * y) + abs(dy * x) + reach)
    # Scaling distant coordinates can move a computed corner across the line.
    error += 8 * np.finfo(float).eps * (abs(px) + abs(py)) * reach
    ties = abs(det - reach) <= error
    hit = (
        (det < reach) & (np.minimum(x, u) < 0.5) & (np.minimum(y, v) < 0.5)
        & (np.maximum(x, u) >= -0.5) & (np.maximum(y, v) >= -0.5)
    )
    if ties.any():
        resolved = _resolve_corners(query, a, b, edge[ties], pixels[point[ties]], scale)
        if resolved is None:
            return None
        hit[ties] = resolved
    return hit


def _split_order(edge, along):
    # At most 500,000 input vertices. Pack the edge ID and the leading
    # bits of a nonnegative distance into one unsigned sort key. Refine
    # tied keys at full precision and keep input order at exact ties.
    if len(edge) < 2048 or along.dtype != np.float64 or np.signbit(along).any():
        return np.lexsort((along, edge))
    key = (edge.astype(np.uint64) << 44) | (along.view(np.uint64) >> 20)
    order = np.argsort(key)
    keys = key[order]
    same = keys[1:] == keys[:-1]
    if same.any():
        slots = np.flatnonzero(np.r_[same, False] | np.r_[False, same])
        rows = order[slots]
        order[slots] = rows[np.lexsort((rows, along[rows], edge[rows]))]
    return order


def first_edges(a, b, vertex_count):
    """Keep the first occurrence of each undirected edge in traversal order."""
    keys = np.minimum(a, b, dtype=np.int64).ravel()
    keys *= vertex_count
    keys += np.maximum(a, b).ravel()
    # Sort edge and position together so a repeated edge always starts
    # with its earliest occurrence, even with an unstable integer sort.
    bits = max(0, len(keys) - 1).bit_length()
    if int(vertex_count)**2 << bits > 1 << 63:
        keep = np.zeros(len(keys), dtype=bool)
        keep[np.unique(keys, return_index=True)[1]] = True
        return keep
    keys <<= bits
    keys |= np.arange(len(keys), dtype=np.int64)
    keys.sort()
    ordered = keys >> bits
    repeated = keys[1:][ordered[1:] == ordered[:-1]]
    keep = np.ones(len(keys), dtype=bool)
    keep[repeated & ((1 << bits) - 1)] = False
    return keep


def _paths(pixels, nodes, owner, start, end, direction, edge, point):
    nodes[point] = True
    # Traverse each segment from its original start. Keep turns inside a
    # line until the first shared vertex, crossing or collapsed U-turn.
    x, y = pixels.T
    dx, dy = direction.T
    origin = start[edge]
    along = (x[point] - x[origin]) * dx[edge] + (y[point] - y[origin]) * dy[edge]
    order = _split_order(edge, along)
    # Every input segment contributes one start before its sorted splits.
    # Their destination slots follow directly from segment ID and split rank.
    counts = np.bincount(edge, minlength=len(start)) + 1
    stops = counts.cumsum()
    origins = np.empty(len(start) + len(edge), dtype=np.intp)
    origins[stops - counts] = start
    origins[edge[order] + np.arange(1, len(edge) + 1)] = point[order]
    targets = np.roll(origins, -1)
    targets[stops - 1] = end
    valid = origins != targets
    if not valid.any():
        return None
    if valid.all():
        # Splits never change line ownership. Only original segment
        # boundaries can start a different line.
        same = np.ones(len(origins) - 1, dtype=bool)
        same[stops[:-1] - 1] = owner[:-1] == owner[1:]
    else:
        groups = np.repeat(owner, counts)[valid]
        origins, targets = origins[valid], targets[valid]
        same = groups[:-1] == groups[1:]
    nodes[targets[:-1][same & (origins[:-1] == targets[1:])]] = True
    first = np.flatnonzero(nodes[origins] | np.r_[True, ~same])
    last = np.r_[first[1:], len(origins)] - 1

    # Duplicate runs have shared vertices at both ends of every segment.
    # As in the overlay, keep only the first direction of each such edge.
    single = first == last
    slots = first[single]
    duplicate = ~first_edges(origins[slots], targets[slots], len(pixels))
    if duplicate.any():
        # A discarded single-edge run removes exactly one origin. All
        # intermediate bends of longer runs stay in traversal order.
        used = np.ones(len(origins), dtype=bool)
        used[slots[duplicate]] = False
        keep = used[first]
        origins = origins[used]
        first, last = first[keep], last[keep]

    # Interleave one final target per run without expanding an integer
    # gather index for every output coordinate.
    sizes = last - first + 2
    ends = sizes.cumsum() - 1
    indices = np.empty(len(origins) + len(ends), dtype=np.intp)
    from_origin = np.ones(len(indices), dtype=bool)
    from_origin[ends] = False
    indices[from_origin] = origins
    indices[ends] = targets[last]
    return pixels.take(indices, axis=0), sizes, indices


@dataclass(frozen=True, slots=True)
class CutRings:
    """Ordered runs of triangle edges, including partially shared rings."""

    xy: np.ndarray
    sizes: np.ndarray

    def __len__(self):
        return len(self.sizes)

    def lines(self):
        return shapely.linestrings(self.xy, indices=np.repeat(np.arange(len(self)), self.sizes))


def cut_nodes(rings, edges, grid):
    """Return ordered XY paths, sizes and shared vertex IDs, or defer exceptional cuts to GEOS."""
    lines = shapely.get_parts(edges)
    packed = isinstance(rings, CutRings)
    if not packed:
        lines = np.concatenate((rings, lines))
    keep = shapely.get_num_coordinates(lines) >= 2
    lines = lines[keep]
    if not np.all(shapely.get_type_id(lines) == shapely.GeometryType.LINESTRING):
        return None
    xy, owner = shapely.get_coordinates(lines, return_index=True)
    if packed:
        xy = np.concatenate((rings.xy, xy))
        owner = np.concatenate((np.repeat(np.arange(len(rings)), rings.sizes), owner + len(rings)))
        terrain_lines = len(rings)
    else:
        terrain_lines = np.count_nonzero(keep[:len(rings)])
    if not len(xy):
        return None
    scale = 1 / grid
    if len(xy) > 500000 or not np.isfinite(xy).all() or np.max(abs(xy)) * scale > 1e10:
        return None
    rows = np.flatnonzero(owner[:-1] == owner[1:])
    a, b = xy.take(rows, axis=0), xy.take(rows + 1, axis=0)
    # A short edge between distinct grid vertices already has fixed ends.
    # A short side of a closed triangle may collapse onto a neighbouring
    # vertex. Keep isolated slivers and fully collapsed rings on GEOS.
    tiny = (np.max(abs(b - a), axis=1) < 2 * grid) & (owner[rows] < terrain_lines)
    if tiny.any():
        ends = np.stack((a[tiny], b[tiny]))
        if np.any(_same(*ends)):
            return None
        off_grid = np.any(ends != np.rint(ends * scale) / scale, axis=(0, 2))
        if off_grid.any():
            ids = np.unique(owner[rows[tiny][off_grid]])
            first = np.searchsorted(owner, ids)
            if not np.all(np.searchsorted(owner, ids + 1) - first == 4):
                return None
            corners = xy[first[:, None] + np.arange(4)]
            if not np.all(_same(corners[:, 0], corners[:, -1])):
                return None
            if np.any(np.ptp(np.floor(corners * scale + 0.5), axis=1).max(axis=1) < 2):
                return None
    terrain_count = np.searchsorted(owner[rows], terrain_lines)
    build_grid = segment_grid.get()
    segments = None
    # Both the crossing pass and snap-square contacts reuse this grid.
    if build_grid is not None and len(a) >= 1024:
        segments = np.column_stack((a, b))

    @lru_cache(maxsize=1)
    def tree():
        return shapely.STRtree(shapely.linestrings(np.stack((a, b), axis=1)))

    def query(rows):
        if search is not None and rows.ndim == 1 and len(rows):
            pairs = search(segments[rows])
            if pairs is not None:
                return pairs
        index = tree()
        boxes = index.geometries[rows] if rows.ndim == 1 else shapely.linestrings(rows.reshape(-1, 2, 2))
        return bounded_pairs(index, boxes, 1 << 22)

    with build_grid(segments) if segments is not None else nullcontext() as search:
        crossings = _crossings(query, a, b, scale, terrain_count, search)
        if crossings is None:
            return None
        pixels, vertex, nodes = _pixels(xy, crossings, scale)
        start, end = vertex[rows], vertex[rows + 1]
        hits = _contacts(query, a, b, pixels, start, end, scale, search)
        if hits is None:
            return None
        return _paths(pixels / scale, nodes, owner[rows], start, end, b - a, *hits)
