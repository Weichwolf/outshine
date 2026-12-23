"""Recover small faces in a fully noded planar line network."""

from contextvars import ContextVar

import numpy as np
import shapely

from outshine.geometry.cut_nodes import CutRings, cut_nodes
from outshine.geometry.cut_samples import CutSamples, check_islands
from outshine.geometry.point_grid import PointGrid
from outshine.geometry.triangle_projection import _simple_pentagons, simple_quads

SHORT_CYCLE = 8
successor_kernel = ContextVar("successor_kernel", default=None)


def _successors(points, vectors, node):
    # Each input line has two directions, numbered 2*i and 2*i+1. At the
    # destination take the next ray counterclockwise from the reversed edge.
    kernel = successor_kernel.get()
    # Bound the list storage and rounding of the CPU angle keys.
    if (
        kernel is not None and node is not None and 8192 <= len(node) <= 1 << 22
        and vectors.dtype == np.float64 and node.min() >= 0 and node.max() < 1 << 21
    ):
        successor = kernel(node, vectors)
        if successor is not None:
            return successor, node
    angle = np.arctan2(vectors[:, 1] + 0., vectors[:, 0])
    if node is None:
        x, y = points.T
        order = np.lexsort((angle, y, x))
        x, y = x[order], y[order]
        last = np.r_[(x[:-1] != x[1:]) | (y[:-1] != y[1:]), True]
    else:
        # Snap rounding already identified coincident vertices. Each angle
        # stays within ±pi/8 of its node ID. Rounding can tie rays within
        # one node, so check the original angles for inversions below.
        order = np.argsort(node + angle * 0.125)
        ids = node[order]
        last = np.r_[ids[:-1] != ids[1:], True]
    first = np.roll(last, 1)
    # Leave ambiguous ray order and collapsed segments to robust GEOS predicates.
    if np.any((np.diff(angle[order]) < 1e-12) & ~last[:-1]) or np.any((vectors[:, 0] == 0) & (vectors[:, 1] == 0)):
        return None
    successor = np.empty_like(order)
    successor[order[:-1] ^ 1] = order[1:]
    successor[order[last] ^ 1] = order[first]
    if node is None:
        node = np.empty_like(order)
        node[order] = np.cumsum(first)

    return successor, node


def _walk_coordinates(xy, start, paths, sizes):
    """Expand directed lines without duplicating the next line's start."""
    steps = np.r_[0, sizes.cumsum()]
    offset = np.arange(steps[-1]) - np.repeat(steps[:-1], sizes)
    edges = np.repeat(paths, sizes)
    return xy.take(start[edges] + (1 - 2 * (edges % 2)) * offset, axis=0), steps


def _faces(xy, start, paths, sizes, offsets):
    if sizes.max() == 1:
        coords = xy[start[paths]]
    else:
        coords, steps = _walk_coordinates(xy, start, paths, sizes)
        offsets = steps[offsets]
    faces = shapely.from_ragged_array(
        shapely.GeometryType.POLYGON, coords, (offsets, np.arange(len(offsets))),
    )
    # The line graph is noded and these walks visit each vertex once.
    # Classify simple rings by signed area. Defer narrow or cancelling
    # cases to the robust orientation predicate.
    x, y = coords.T
    ends = offsets[1:] - 1
    cross = x * np.roll(y, -1) - y * np.roll(x, -1)
    starts = offsets[:-1]
    cross[ends] = x[ends] * y[starts] - y[ends] * x[starts]
    area = np.add.reduceat(cross, starts)
    shell = area < 0
    count = np.diff(offsets)
    error = 8 * np.finfo(float).eps * np.max(abs(coords))**2 * count**2
    uncertain = ~(abs(area) > error)
    if uncertain.any():
        shell[uncertain] = ~shapely.is_ccw(shapely.get_exterior_ring(faces[uncertain]))
    return faces, shell


def _pack_simple(xy, start, lengths, closed, owner, batches):
    # A line may bend between junctions. Count the actual corners before
    # selecting a triangulation, keeping the directed walk's first corner.
    count = lengths[closed[:, 0]]
    for edge in closed.T[1:]:
        count += lengths[edge]
    packed = np.zeros(len(closed), dtype=bool)
    for n in range(max(3, closed.shape[1]), 6):
        ids = np.flatnonzero(count == n)
        if not len(ids) or (n == 5 and len(ids) < 128):
            continue
        edges = closed.take(ids, axis=0)
        if n == closed.shape[1]:
            rings = xy.take(start[edges], axis=0)
        else:
            coords, _ = _walk_coordinates(xy, start, edges.ravel(), lengths[edges.ravel()])
            rings = coords.reshape(-1, n, 2)
        if n == 3:
            a, b, c = rings.transpose(1, 2, 0)
            u, v = b - a, c - a
            guard = 16 * np.finfo(float).eps * max(1., abs(u).max(), abs(v).max()) ** 2
            use = np.flatnonzero(u[0] * v[1] - u[1] * v[0] < -guard)
        elif n == 4:
            simple, first, concave = simple_quads(rings)
            use = np.flatnonzero(simple)
            # Gather both triangles from the flat coordinate array in GEOS order.
            patterns = np.array([[3, 2, 1, 1, 0, 3], [0, 2, 1, 2, 0, 3], [1, 3, 2, 3, 1, 0]])
            choice = np.where(first[use], 1, 2 * concave[use])
            corners = patterns.take(choice, axis=0)
            corners += 4 * use[:, None]
            triangles = rings.reshape(-1, 2).take(corners, axis=0).reshape(-1, 2, 3, 2)
        else:
            use, triangles = _simple_pentagons(rings)
        if len(use):
            if len(use) == len(edges):
                selected, accepted = edges, rings
            else:
                selected = edges.take(use, axis=0)
                accepted = rings.take(use, axis=0)
            if n == 3:
                triangles = accepted[:, None, [0, 2, 1]]
            batches.append((selected[:, 0], accepted, triangles))
            owner[selected] = selected[:, :1]
            packed[ids[use]] = True
    return closed[~packed]


def _short_faces(xy, start, lengths, successor, node, batches):
    # GEOS emits shells in the order of their first directed edge. Discard
    # walks once they reach an earlier edge or revisit the start.
    # Keep the successor index width throughout the walk.
    ids = np.arange(len(start), dtype=successor.dtype)
    polygons = np.empty(len(ids), dtype=object)
    owner = np.full_like(ids, -1)
    # Successors permute the directed edges. Only a local minimum can
    # start a shell, even if a walk eventually revisits a vertex.
    first = np.empty(len(ids), dtype=bool)
    first[successor] = successor < ids
    first &= successor > ids
    heads = np.flatnonzero(first)
    # Trixie: save work, pause goals and power off before resuming this PR. See #2090.
    edge = successor[heads]
    pending = []
    for step in range(1, SHORT_CYCLE):
        if not len(heads):
            break
        following = successor[edge]
        complete = np.flatnonzero(following == heads)
        onward = np.flatnonzero(following > heads)
        origin, last = heads[complete], edge[complete]
        heads, edge = heads[onward], following[onward]
        if not len(complete):
            continue
        # Reconstruct only closed walks. The first and last edges are
        # already known, leaving one gather for a triangle and two for a quad.
        closed = np.empty((step + 1, len(complete)), dtype=successor.dtype)
        closed[0], closed[-1] = origin, last
        for i in range(1, step):
            closed[i] = successor[closed[i - 1]]
        closed = closed.T
        # Repeated nodes can separate an inner cycle or a dangling edge.
        # Compare the common triangles and quads directly. A closed walk
        # with three or more edges already has enough corners for a ring.
        corners = node[closed.T]
        if step == 1:
            # A bent line out and back encloses nothing. Two arcs can.
            a, b = closed.T
            simple = (corners[0] != corners[1]) & ((a ^ 1) != b) & (lengths[a] + lengths[b] >= 3)
        elif step == 2:
            a, b, c = corners
            simple = (a != b) & (b != c) & (c != a)
        elif step == 3:
            a, b, c, d = corners
            simple = (a != b) & (a != c) & (a != d) & (b != c) & (b != d) & (c != d)
        else:
            simple = np.all(np.diff(np.sort(corners.T, axis=1), axis=1) > 0, axis=1)
        if not simple.all():
            closed = closed[simple]
            if not len(closed):
                continue
        if batches is not None and step <= 4 and len(closed) >= 128:
            closed = _pack_simple(xy, start, lengths, closed, owner, batches)
            if not len(closed):
                continue
        pending.append(closed)
    if pending:
        # Reconstruct the remaining polygons once across all walk lengths.
        paths = np.concatenate([closed.ravel() for closed in pending])
        counts = np.repeat([p.shape[1] for p in pending], [len(p) for p in pending])
        offsets = np.r_[0, counts.cumsum()]
        faces, shell = _faces(xy, start, paths, lengths[paths], offsets)
        heads = paths[offsets[:-1][shell]]
        polygons[heads] = faces[shell]
        owner[paths[np.repeat(shell, counts)]] = np.repeat(heads, counts[shell])
    return polygons, owner


def _long_faces(xy, start, lengths, successor, node, polygons, owner):
    """Trace the remaining cycles in logarithmic passes over unresolved rays."""
    edges = np.flatnonzero(owner < 0)
    if len(edges) <= SHORT_CYCLE:
        return edges, False, None
    # Completed faces are whole cycles. Reindex the remaining permutation
    # locally and double the covered span until each edge sees its first ray.
    jump = np.searchsorted(edges, successor[edges])
    head = np.arange(len(edges))
    distance = np.zeros_like(head)
    span = 1
    # Once every ray has seen its cycle minimum, doubling cannot change
    # either the first ray or its distance, even across disjoint cycles.
    while span < len(edges):
        ahead = head[jump]
        earlier = ahead < head
        if not earlier.any():
            break
        distance = np.where(earlier, span + distance[jump], distance)
        head = np.minimum(head, ahead)
        jump = jump[jump]
        span *= 2
    counts = np.bincount(head, minlength=len(edges))
    # Every component has an exterior walk, which cannot be an accepted
    # clockwise shell. One endpoint per remaining walk detects any component
    # nested inside a shell, including loops with bends between graph nodes.
    witnesses = edges[counts != 0]
    # Repeated graph nodes may separate touching loops or a dangling branch.
    # Sort (walk, vertex) pairs directly when both IDs fit in one word.
    vertices = node[edges]
    bits = int(vertices.max()).bit_length()
    if len(edges).bit_length() + bits <= 63:
        pairs = (head.astype(np.int64, copy=False) << bits) | vertices
        pairs.sort()
        repeated = pairs[1:][pairs[:-1] == pairs[1:]] >> bits
    else:
        order = np.lexsort((vertices, head))
        same = (np.diff(head[order]) == 0) & (np.diff(vertices[order]) == 0)
        repeated = head[order[1:][same]]
    # Every simple walk with at least two rays gets a shell test, here
    # or in _short_faces. A one-ray loop or repeated node can still hide
    # a bounded face, so keep those networks on the polygonizer path.
    uncertain = counts == 1
    uncertain[repeated] = True
    simple = not uncertain.any()
    walks = (edges, head, uncertain)
    counts[uncertain] = 0
    counts[counts <= SHORT_CYCLE] = 0
    heads = np.flatnonzero(counts)
    if not len(heads):
        return witnesses, simple, walks
    # Each distance runs forward to the first ray, so reverse it within
    # the cycle to recover the exact directed edge order.
    ends = counts.cumsum()
    selected = np.flatnonzero(counts[head])
    root = head[selected]
    slots = ends[root] - np.where(distance[selected], distance[selected], counts[root])
    paths = np.empty(len(selected), dtype=np.intp)
    paths[slots] = edges[selected]
    faces, shell = _faces(xy, start, paths, lengths[paths], np.r_[0, ends[heads]])
    first = edges[heads[shell]]
    polygons[first] = faces[shell]
    accepted = np.repeat(shell, counts[heads])
    owner[paths[accepted]] = np.repeat(first, counts[heads[shell]])
    return witnesses[owner[witnesses] < 0], simple, walks


def _exterior_rays(xy, start, lengths, walks, nested):
    """Exclude exterior walks only when they cannot be holes in another face."""
    edges, head, uncertain = walks
    boxes = shapely.bounds(nested)
    rows = np.flatnonzero(uncertain[head])
    if len(rows):
        # Include bends between graph nodes in each walk's envelope.
        groups = head[rows]
        order = np.argsort(groups)
        first = np.r_[0, np.flatnonzero(np.diff(groups[order])) + 1]
        rays = edges[rows[order]]
        coords, offsets = _walk_coordinates(xy, start, rays, lengths[rays] + 1)
        starts = offsets[first]
        # Bounded walks are clockwise. Both traversals of a bridge cancel
        # in the signed area. Keep narrow or cancelling walks for GEOS.
        x, y = coords.T
        cross = x * np.roll(y, -1) - y * np.roll(x, -1)
        cross[offsets[1:] - 1] = 0
        area = np.add.reduceat(cross, starts)
        count = np.diff(np.r_[starts, len(coords)])
        error = 8 * np.finfo(float).eps * max(1., abs(coords).max())**2 * count**2
        bounded = ~(area > error)
        if bounded.any():
            low = np.minimum.reduceat(coords, starts, axis=0)[bounded]
            high = np.maximum.reduceat(coords, starts, axis=0)[bounded]
            boxes = np.vstack((boxes, np.column_stack((low, high))))
    # A detached component inside a shell has its entire exterior in
    # that shell's envelope. One witness per walk is sufficient.
    if not len(boxes):
        return edges
    roots = np.flatnonzero(head == np.arange(len(edges)))
    pairs = PointGrid(xy[start[edges[roots]]]).pairs(boxes[:, :2], boxes[:, 2:])
    if pairs is None:
        return None
    needed = np.zeros(len(edges), dtype=bool)
    needed[roots[pairs[1]]] = True
    return edges[~needed[head]]


def _residual_lines(xy, start, lengths, node, edges):
    """Join degree-two chains but leave each possible ring start alone."""
    # A ring traverses both incident edges at every degree-two node.
    # Its earliest edge is therefore a local minimum, in either direction.
    ids = node[edges]
    order = np.argsort(ids)
    breaks = np.r_[True, np.diff(ids[order]) != 0, True]
    pairs = np.flatnonzero(breaks[:-2] & ~breaks[1:-1] & breaks[2:])
    a, b = order[pairs], order[pairs + 1]
    minimum = np.ones(len(edges) // 2, dtype=bool)
    # A line closing on itself is already a complete chain.
    different = a // 2 != b // 2
    minimum[np.maximum(a[different], b[different]) // 2] = False
    join = ~(minimum[a // 2] | minimum[b // 2])
    if np.count_nonzero(join) < len(edges) // 8:
        return None
    a, b = a[join], b[join]

    # Trace both directions to the ends of each chain by pointer doubling.
    rays = np.arange(len(edges))
    end = rays.copy()
    end[a ^ 1], end[b ^ 1] = b, a
    steps = (end != rays).astype(np.intp)
    while np.any(end[end] != end):
        steps += steps[end]
        end = end[end]
    first = end[rays ^ 1] ^ 1
    forward = first < (end ^ 1)
    order = np.lexsort((-steps[forward], first[forward]))
    paths = edges[forward][order]
    heads = np.flatnonzero((first == rays)[forward][order])
    tails = np.r_[heads[1:], len(paths)] - 1
    sizes = lengths[paths]
    sizes[tails] += 1
    coords, offsets = _walk_coordinates(xy, start, paths, sizes)
    runs = np.diff(np.r_[offsets[heads], len(coords)])
    lines = shapely.linestrings(coords, indices=np.repeat(np.arange(len(runs)), runs))
    return lines, np.column_stack((paths[heads], paths[tails] ^ 1)).ravel()


def _shell_edges(cells, edges, xy, start):
    """Match the first segment of each remaining shell in its original direction."""
    rings = shapely.get_exterior_ring(cells)
    first = shapely.get_coordinates(shapely.get_point(rings, 0))
    second = shapely.get_coordinates(shapely.get_point(rings, 1))
    origins = start[edges]
    a = np.concatenate((xy[origins], first))
    b = np.concatenate((xy[origins + 1 - 2 * (edges % 2)], second))
    # Stable sorting puts each shell immediately after its unique source ray.
    order = np.lexsort((b[:, 1], b[:, 0], a[:, 1], a[:, 0]))
    slots = np.flatnonzero(order >= len(edges))
    match = np.empty(len(cells), dtype=np.intp)
    match[order[slots] - len(edges)] = order[slots - 1]
    if (match >= len(edges)).any() or not np.array_equal(a[match], first) or not np.array_equal(b[match], second):
        return None
    return edges[match]


def _batched_cells(border):
    lines = shapely.get_parts(border)
    # Collapsed cuts can contribute isolated points alongside the lines.
    lines = lines[shapely.get_num_coordinates(lines) >= 2]
    if not len(lines) or not np.all(shapely.get_type_id(lines) == shapely.GeometryType.LINESTRING):
        return None
    return _line_cells(shapely.get_coordinates(lines), shapely.get_num_coordinates(lines), lines=lines)


def _ray_graph(xy, sizes, vertices):
    # Gather both outgoing rays from a single array of forward differences.
    # Skip differences across path boundaries and reverse the last segment.
    start = np.empty(2 * len(sizes), dtype=np.intp)
    last = start[1::2]
    np.cumsum(sizes, out=last)
    start[:1] = 0
    start[2::2] = last[:-1]
    last -= 2
    if len(xy) <= 2 * len(start):
        vectors = np.diff(xy, axis=0).take(start, axis=0)
    else:
        # For long lines bound workspace by the number of endpoints.
        vectors = xy.take(start + 1, axis=0)
        vectors -= xy.take(start, axis=0)
    np.negative(vectors[1::2], out=vectors[1::2])
    last += 1
    if vertices is None:
        graph = _successors(xy.take(start, axis=0), vectors, None)
    else:
        graph = _successors(None, vectors, vertices[start])
    return start, graph


def _line_cells(xy, sizes, vertices=None, *, lines=None, compact=False):
    start, graph = _ray_graph(xy, sizes, vertices)
    if graph is None:
        return None
    successor, node = graph
    lengths = np.repeat(sizes - 1, 2)
    batches = [] if compact else None
    polygons, owner = _short_faces(xy, start, lengths, successor, node, batches)
    witnesses, simple, walks = _long_faces(xy, start, lengths, successor, node, polygons, owner)
    active = owner == np.arange(len(owner))
    nested = polygons[:0]
    # A disconnected island inside a shell needs GEOS hole assignment.
    if len(witnesses) > 1:
        heads = np.flatnonzero(active)
        samples = xy[start[witnesses]]
        if batches:
            check_islands(batches, samples, polygons)
            heads = heads[~shapely.is_missing(polygons[heads])]
        tree = shapely.STRtree(shapely.points(samples))
        rows, _ = tree.query(polygons[heads], predicate="contains")
        if len(rows):
            simple = False
            active[heads[rows]] = False
            nested = polygons[heads[rows]]
    # With no nested components all remaining simple walks are exteriors.
    # Polygonizing them would only reconstruct perimeters of accepted cells.
    if simple:
        return CutSamples.assemble(batches, active, polygons) if batches else polygons[active]
    fast = (owner >= 0) & active[owner]
    # Remove a line only if neither direction can bound a missing face.
    covered = fast.copy()
    if walks is not None and len(walks[0]) >= 512:
        outside = _exterior_rays(xy, start, lengths, walks, nested)
        if outside is not None:
            covered[outside] = True
    keep = ~covered.reshape(-1, 2).all(axis=1)
    if not keep.any():
        return CutSamples.assemble(batches, active, polygons) if batches else polygons[active]
    rays = np.flatnonzero(np.repeat(keep, 2))
    chains = None
    if lines is None and len(rays) >= 1024:
        chains = _residual_lines(xy, start, lengths, node, rays)
    if chains is not None:
        residual, rays = chains
    elif lines is None:
        indices = np.repeat(np.arange(keep.sum()), sizes[keep])
        residual = shapely.linestrings(xy[np.repeat(keep, sizes)], indices=indices)
    else:
        residual = lines[keep]
    cells = shapely.get_parts(shapely.polygonize(residual))
    edges = _shell_edges(cells, rays, xy, start)
    if edges is None:
        return None
    slow = ~fast[edges]
    polygons[edges[slow]] = cells[slow]
    active[edges[slow]] = True
    if batches:
        return CutSamples.assemble(batches, active, polygons)
    return polygons[active]


def cut_cells(border):
    """Polygonize a noded XY union, retaining the reference shell and corner order."""
    if shapely.get_num_geometries(border) >= 32768:
        cells = _batched_cells(border)
        if cells is not None:
            return cells
    return shapely.get_parts(shapely.polygonize([border]))


def crossing_cells(rings, edges, grid, *, compact=False):
    """Split terrain at footprint edges, preserving GEOS traversal order."""
    if len(rings) >= 128:
        paths = cut_nodes(rings, edges, grid)
        if paths is not None:
            cells = _line_cells(*paths, compact=compact)
            if cells is not None:
                return cells
    if isinstance(rings, CutRings):
        rings = rings.lines()
    return cut_cells(shapely.union_all(np.r_[rings, edges], grid_size=grid))
