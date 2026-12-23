"""Find segment contacts and strict point containment on terrain triangles."""

from contextvars import ContextVar
from functools import lru_cache

import numpy as np
import shapely

from .mesh_buffers import face_polygons

point_distance_kernel = ContextVar("point_distance_kernel", default=None)
surface_part_kernel = ContextVar("surface_part_kernel", default=None)
segment_grid = ContextVar("segment_grid", default=None)


def segment_distance(x, y, x0, y0, x1, y1):
    """Match the segment projection, including clamped and coincident endpoints."""
    dx, dy = x1 - x0, y1 - y0
    u, v = x - x0, y - y0
    length2 = dx * dx + dy * dy
    safe = np.where(length2 == 0, 1., length2)
    t = (u * dx + v * dy) / safe
    normal = abs((v * dx - u * dy) / safe) * np.sqrt(safe)
    start = np.sqrt(u * u + v * v)
    end = np.sqrt((x - x1)**2 + (y - y1)**2)
    return np.where(t <= 0, start, np.where(t >= 1, end, normal))


def _contacts(triangles, lines, tolerance):
    # A separating axis is normal to a triangle edge or to the segment.
    # Classify only strict signs. Defer uncertain contacts to GEOS.
    a, b, c = triangles.transpose(1, 2, 0).copy()
    p, q = lines.transpose(1, 2, 0).copy()

    def side(origin, direction, point):
        delta = point - origin
        det = direction[0] * delta[1] - direction[1] * delta[0]
        return (det > tolerance).astype(np.int8) - (det < -tolerance)

    winding = side(a, b - a, c)
    inside = winding != 0
    outside = np.zeros(len(triangles), dtype=bool)
    for start, end in ((a, b), (b, c), (c, a)):
        edge = end - start
        best = np.maximum(winding * side(start, edge, p), winding * side(start, edge, q))
        outside |= best < 0
        inside &= best > 0

    direction = q - p
    sides = [side(p, direction, corner) for corner in (a, b, c)]
    low, high = np.minimum.reduce(sides), np.maximum.reduce(sides)
    outside |= (low > 0) | (high < 0)
    inside &= (low < 0) & (high > 0)
    uncertain = ~(inside | outside)
    if uncertain.any():
        inside[uncertain] = shapely.intersects(
            face_polygons(triangles[uncertain]), shapely.linestrings(lines[uncertain]),
        )
    return inside


def bounded_pairs(index, blocks, budget, *, predicate=None):
    # Scattered triangles can give every block a tile-wide envelope.
    # Limit even the first query before falling back to the face index.
    batch = max(1, (1 << 21) // max(1, len(index)))
    pairs = []
    for first in range(0, len(blocks), batch):
        rows = index.query(blocks[first:first + batch], predicate=predicate)
        budget -= rows.shape[1]
        if budget < 0:
            return None
        rows[0] += first
        pairs.append(rows)
    return np.concatenate(pairs, axis=1)


def _grid_parents(grid, ground, source, samples):
    xy = np.ascontiguousarray(ground[:, :, :2])
    numeric = isinstance(samples, np.ndarray) and samples.ndim == 2
    points = np.ascontiguousarray(samples, dtype=float) if numeric else shapely.get_coordinates(samples)
    if points.shape[1:] != (2,):
        return None
    if len(points) != len(samples) or not np.isfinite(xy).all() or not np.isfinite(points).all():
        return None
    with grid(xy, parent_count=len(points)) as query:
        owners = query(points)
    if owners is None:
        return None
    # -1 denotes a miss. -2 needs exact predicates or several ordered owners.
    pending = np.flatnonzero(owners == -2)
    if len(pending):
        if source is None:
            source = face_polygons(xy)
        subset = shapely.points(samples[pending]) if numeric else samples[pending]
        cells, faces = shapely.STRtree(source).query(subset, predicate="within")
        if np.any(cells[1:] == cells[:-1]):
            direct = np.flatnonzero(owners >= 0)
            rows = np.concatenate((direct, pending[cells]))
            faces = np.concatenate((owners[direct], faces))
            return np.stack((rows, faces))[:, np.argsort(rows, kind="stable")]
        owners = owners.copy()
        owners[pending[cells]] = faces
    rows = np.flatnonzero(owners >= 0)
    return np.stack((rows, owners[rows]))


def triangle_parents(ground, source, samples):
    """Match polygonized cells to all strictly containing faces in tree order."""
    grid = segment_grid.get()
    if (
        grid is not None and ground.dtype == np.float64
        and 256 <= len(ground) <= 500000 and 512 <= len(samples) <= 1000000
    ):
        pairs = _grid_parents(grid, ground, source, samples)
        if pairs is not None:
            return pairs
    if isinstance(samples, np.ndarray) and samples.ndim == 2:
        samples = shapely.points(samples)
    if source is None:
        source = face_polygons(ground[:, :, :2])
    tree = shapely.STRtree(source)
    if len(samples) < 512 or len(tree) == 0 or ground.dtype != np.float64:
        return tree.query(samples, predicate="within")

    # Bound even a batch whose triangle envelopes all overlap. Use the
    # tree's predicate directly when a dense overlap defeats the filter.
    coords = ground[:, :, :2].transpose(1, 2, 0).copy()
    tolerance = 64 * np.finfo(float).eps * max(1., abs(coords).max())**2
    points = shapely.get_coordinates(samples).T.copy()
    if points.shape[1] != len(samples):
        return tree.query(samples, predicate="within")
    matches = []
    for start in range(0, len(samples), 16384):
        cells = samples[start:start + 16384]
        pairs = bounded_pairs(tree, cells, 8 * len(cells))
        if pairs is None:
            rest = tree.query(samples[start:], predicate="within")
            rest[0] += start
            matches.append(rest)
            break
        rows, faces = pairs
        rows += start
        x, y = points[:, rows]
        a, b, c = [(vx[faces] - x, vy[faces] - y) for vx, vy in coords]

        def side(p, q):
            return p[0] * q[1] - p[1] * q[0]

        # Uniform signs work for either winding. Resolve cancellation,
        # degenerate faces and exact edge contacts with the original test.
        u, v, w = side(a, b), side(b, c), side(c, a)
        low = np.minimum(np.minimum(u, v), w)
        high = np.maximum(np.maximum(u, v), w)
        inside = (low > tolerance) | (high < -tolerance)
        uncertain = ~(inside | ((low < -tolerance) & (high > tolerance)))
        if uncertain.any():
            inside[uncertain] = shapely.within(samples[rows[uncertain]], source[faces[uncertain]])
        matches.append((rows[inside], faces[inside]))
    return np.concatenate(matches, axis=1)


def crossing_mask(xy, lines, segments):
    """Index adjacent runs and expand only touched blocks into candidate pairs."""
    width = 8
    flat = xy.reshape(-1, 2)
    starts = np.arange(0, len(flat), 3 * width)
    low = np.column_stack([np.minimum.reduceat(axis, starts) for axis in flat.T])
    high = np.column_stack([np.maximum.reduceat(axis, starts) for axis in flat.T])
    blocks = shapely.box(*low.T, *high.T)
    pairs = bounded_pairs(shapely.STRtree(segments), blocks, 2 * len(xy), predicate="intersects")
    if pairs is None:
        return None
    block, segment = pairs

    # Bound cancellation in the two products of coordinate differences.
    scale = max(1.0, abs(low).max(), abs(high).max(), abs(lines).max())
    tolerance = 64 * np.finfo(float).eps * scale**2
    hits = np.zeros(len(xy), dtype=bool)
    limits = []
    for (a, b, c), (p, q) in zip(xy.T, lines.T, strict=True):
        limits.append((
            np.minimum(np.minimum(a, b), c), np.maximum(np.maximum(a, b), c),
            np.minimum(p, q), np.maximum(p, q),
        ))
    batch = 16384
    for first in range(0, len(block), batch):
        rows = slice(first, first + batch)
        faces = (block[rows, None] * width + np.arange(width)).ravel()
        edges = np.repeat(segment[rows], width)
        # The final partial block may repeat its last triangle.
        np.minimum(faces, len(xy) - 1, out=faces)
        keep = ~hits[faces]
        for lo, hi, start, end in limits:
            keep &= (lo[faces] <= end[edges]) & (hi[faces] >= start[edges])
        faces, edges = faces[keep], edges[keep]
        contact = _contacts(xy[faces], lines[edges], tolerance)
        hits[faces[contact]] = True
    return hits


def polygon_clearance(xy, parts, owners, inner, outer):
    """Return 1 inside the inner margin, 0 beyond the outer margin and -1 for exact checks."""
    kernel = surface_part_kernel.get()
    if kernel is None or not 4096 <= len(xy) <= 1 << 19 or not 0.01 <= inner <= outer <= 1e4:
        return None
    if xy.shape[1:] != (2,) or owners.shape != (len(xy),) or owners.dtype.kind not in "iu":
        return None
    if owners.min() < 0 or owners.max() >= len(parts) or not np.all(shapely.get_type_id(parts) == shapely.GeometryType.POLYGON):
        return None
    sizes = shapely.get_num_coordinates(parts)
    if sizes.min() < 4 or sizes.sum() > 1 << 20 or sizes.max() > 4096 or sizes[owners].sum() > 1 << 26:
        return None
    vertices = shapely.get_coordinates(parts)
    if not (np.max(abs(xy)) <= 1e7 and np.max(abs(vertices)) <= 1e7):
        return None
    # Every closed ring contributes one fewer edge than coordinates.
    use = np.ones(len(vertices), dtype=bool)
    holes = shapely.get_num_interior_rings(parts)
    offsets = sizes.cumsum()
    use[offsets - 1] = False
    # Only expand rings for the buildings with courtyards.
    rows = np.flatnonzero(holes)
    if len(rows):
        rings, parent = shapely.get_rings(parts[rows], return_index=True)
        local = shapely.get_num_coordinates(rings).cumsum() - sizes[rows].cumsum()[parent]
        use[offsets[rows[parent]] + local - 1] = False
    starts = np.flatnonzero(use).astype(np.int32)
    ends = np.r_[np.int32(0), (sizes - holes - 1).cumsum(dtype=np.int32)]
    ranges = np.column_stack((ends[owners], ends[owners + 1]))
    # Send both threshold ties and the entire round-offset band to GEOS.
    guard = 1e-6
    limits = ((inner - guard)**2, (outer + guard)**2)
    return kernel(np.ascontiguousarray(xy, dtype=float), vertices, starts, ranges, limits=limits)


def first_containing_parts(points, parts):
    """Index edges in horizontal bands for strict first-polygon membership."""
    kernel = surface_part_kernel.get()
    if kernel is None or not 4096 <= len(points) <= 1000000 or not 1 <= len(parts) <= 500000:
        return None
    numeric = isinstance(points, np.ndarray) and points.ndim == 2
    if not numeric and not np.all(shapely.get_type_id(points) == shapely.GeometryType.POINT):
        return None
    if not np.all(shapely.get_type_id(parts) == shapely.GeometryType.POLYGON):
        return None
    count = shapely.get_num_coordinates(parts).sum()
    if not 4 <= count <= 500000:
        return None
    xy = np.ascontiguousarray(points, dtype=float) if numeric else shapely.get_coordinates(points)
    if xy.shape[1:] != (2,):
        return None
    rings, parent = shapely.get_rings(parts, return_index=True)
    vertices, ring = shapely.get_coordinates(rings, return_index=True)
    if len(xy) != len(points) or not np.isfinite(xy).all() or not np.isfinite(vertices).all():
        return None
    # A horizontal ray crosses only edges whose closed Y interval meets
    # its band. Sort stably so the first containing part wins across labels.
    y = vertices[:, 1]
    low = y.min()
    bands = min(1024, 1 + len(vertices) // 16)
    scale = bands / max(np.ptp(y), 1e-6)

    def band(values):
        return np.clip((values - low) * scale, 0, bands - 1).astype(np.int32)

    start = np.flatnonzero(ring[1:] == ring[:-1])
    bins = band(y)
    a, b = bins[start], bins[start + 1]
    widths = abs(a - b) + 1
    if widths.sum() > 1 << 21:
        return None
    rows = np.repeat(np.arange(len(start)), widths)
    keys = np.arange(len(rows)) + (np.minimum(a, b) + widths - widths.cumsum())[rows]
    counts = np.bincount(keys, minlength=bands)
    selected = band(xy[:, 1])
    if counts.max() > 4096 or counts[selected].sum() > 1 << 27:
        return None
    ends = counts.cumsum(dtype=np.int32)
    ranges = np.column_stack((np.r_[np.int32(0), ends[:-1]], ends))[selected]
    indices = start[rows[keys.argsort(kind="stable")]]
    edges = np.column_stack((indices, parent[ring[indices]])).astype(np.int32)
    return kernel(xy, vertices, edges, ranges)


def segment_index(geometries):
    parts, owners = shapely.get_parts(geometries, return_index=True)
    parts, parent = shapely.get_parts(parts, return_index=True)
    points, lines = shapely.get_coordinates(parts, return_index=True)
    starts = np.flatnonzero(lines[:-1] == lines[1:])
    edges = shapely.linestrings(points[starts[:, None] + [0, 1]])
    return shapely.STRtree(edges), owners[parent[lines[starts]]]


def line_margin_distance(edge, xy, width):
    """Return exact distances within the transition and saturate beyond it."""
    if (
        len(xy) >= 256 and isinstance(edge, (shapely.LineString, shapely.MultiLineString))
        and shapely.get_num_coordinates(edge) >= 32
    ):
        reach = np.max(width)
        if 0 < reach < np.inf:
            index, _ = segment_index((edge,))
            gaps = grid_distances(index, xy, reach)
            if gaps is None:
                gaps = segment_clearance(index)(xy, reach)
            return gaps
    return shapely.distance(shapely.points(xy), edge)


def grid_distances(index, xy, reach, *, owners=None, points=None, owner_only=False):
    """Reduce bounded distance queries in the segment grid without materializing pairs."""
    grid = segment_grid.get()
    if grid is None or reach is None or not 0 < reach < np.inf:
        return None
    if not (1024 <= len(xy) <= 1 << 22 and 1 <= len(index) <= 500000):
        return None
    # Dense obstacle networks make even a few thousand clearance samples
    # expensive on the CPU. Bound the grid upload relative to the query.
    if owners is None and len(xy) < 8192 and not 1024 <= len(index) <= 8 * len(xy):
        return None
    samples = np.ascontiguousarray(xy, dtype=float)
    lines = shapely.get_coordinates(index.geometries)
    if samples.shape[1:] != (2,) or len(lines) != 2 * len(index):
        return None
    if not np.isfinite(samples).all() or not np.isfinite(lines).all():
        return None
    with grid(lines.reshape(-1, 4), sample_count=len(samples)) as query:
        ids = query(
            samples, reach=reach, unique_edge=owners is not None,
            edge_owners=owners if owner_only else None,
        )
    if ids is None:
        return None
    gaps = np.full(len(samples), np.inf)
    rows = np.flatnonzero(ids >= 0)
    edges = lines.reshape(-1, 4)[ids[rows]]
    gaps[rows] = segment_distance(*samples[rows].T, *edges.T)
    # Equal distances to incident edges are interchangeable only for
    # distance-only queries. For bank ownership keep the original tree order.
    ties = np.flatnonzero(ids == -2)
    if owners is not None:
        gaps[gaps > reach] = np.inf
        nearest = np.where(np.isfinite(gaps), ids, -1).astype(np.intp)
        for start in range(0, len(ties), 8192):
            rows = ties[start:start + 8192]
            subset = shapely.points(samples[rows]) if points is None else points[rows]
            hits, chosen, exact = _ordered_nearest(index, subset, reach, owners)
            gaps[rows[hits]] = exact
            nearest[rows[hits]] = chosen
        return gaps, nearest
    if len(ties):
        _, gaps[ties] = index.query_nearest(
            shapely.points(samples[ties]), all_matches=False, return_distance=True,
        )
    gaps[gaps > reach] = np.inf
    return gaps


def _ordered_nearest(index, samples, reach, owners):
    (hits, ids), gaps = index.query_nearest(samples, max_distance=reach, return_distance=True)
    order = np.lexsort((owners[ids], gaps, hits))
    _, starts = np.unique(hits[order], return_index=True)
    chosen = order[starts]
    return hits[chosen], ids[chosen], gaps[chosen]


def segment_clearance(index, *, owners=None):
    """Query distances and optional segment IDs in owner order.

    With owner_only, any tied segment of the winning owner is interchangeable.
    """
    @lru_cache(maxsize=1)
    def band(reach):
        # Round outwards so the envelope includes points at the search limit.
        bounds = shapely.bounds(index.geometries)
        bounds[:, :2] = np.nextafter(bounds[:, :2] - reach, -np.inf)
        bounds[:, 2:] = np.nextafter(bounds[:, 2:] + reach, np.inf)
        return shapely.STRtree(shapely.box(*bounds.T))

    @lru_cache(maxsize=1)
    def endpoints():
        return shapely.get_coordinates(index.geometries).reshape(-1, 2, 2).transpose(1, 2, 0).copy()

    def clearance(xy, reach, *, points=None, owner_only=False):
        if owners is not None:
            ranked = grid_distances(index, xy, reach, owners=owners, points=points, owner_only=owner_only)
            if ranked is not None:
                return ranked
        result = np.full(len(xy), np.inf)
        if owners is not None:
            nearest = np.full(len(xy), -1, dtype=np.intp)
        # A second tree only pays for itself with enough sample positions.
        search = None
        bounded = reach is not None and 0 < reach < np.inf
        # For sparse samples probe the existing segment tree with expanded
        # point envelopes instead of building a second tree around every edge.
        windows = bounded and owners is None and 128 <= len(xy) < len(index) <= 8 * len(xy)
        if bounded and not windows and len(xy) >= max(128, len(index) // 4):
            search = band(reach)
        for first in range(0, len(xy), 8192):
            batch = xy[first:first + 8192]
            samples = shapely.points(batch) if points is None else points[first:first + len(batch)]
            # A cluster of overlapping envelopes should only switch its
            # own batch to nearest-neighbour traversal.
            if windows:
                positions = np.asarray(batch[:, :2], dtype=float)
                low = np.nextafter(positions - reach, -np.inf)
                high = np.nextafter(positions + reach, np.inf)
                boxes = shapely.linestrings(np.stack((low, high), axis=1))
                pairs = bounded_pairs(index, boxes, 32 * len(samples))
            else:
                pairs = bounded_pairs(search, samples, 16 * len(samples)) if search is not None else None
            ties = None
            if pairs is not None:
                hits, segments = pairs
                if len(hits) < 256:
                    gaps = shapely.distance(samples[hits], index.geometries[segments])
                else:
                    (x0, y0), (x1, y1) = endpoints()
                    x, y = np.asarray(batch, dtype=float)[:, :2].T
                    gaps = segment_distance(
                        x[hits], y[hits], x0[segments], y0[segments], x1[segments], y1[segments],
                    )
                best = result[first:first + len(samples)]
                np.minimum.at(best, hits, gaps)
                best[best > reach] = np.inf
                if owners is None:
                    continue
                chosen = gaps == best[hits]
                rows = hits[chosen]
                nearest[first + rows] = segments[chosen]
                if owner_only:
                    # Exact minima from the bounded query already identify the
                    # body unless the tied segments belong to different bodies.
                    other = owners[segments[chosen]] != owners[nearest[first + rows]]
                    ties = np.unique(rows[other])
                else:
                    # GEOS traversal order decides ties within one owner.
                    ties = np.flatnonzero(np.bincount(rows) > 1)
                if not len(ties):
                    continue
                samples = samples[ties]
            if owners is None:
                (hits, _), gaps = index.query_nearest(
                    samples, max_distance=reach, all_matches=False, return_distance=True,
                )
            else:
                hits, ids, gaps = _ordered_nearest(index, samples, reach, owners)
                if ties is not None:
                    hits = ties[hits]
                nearest[first + hits] = ids
            result[first + hits] = gaps
        if owners is not None:
            return result, nearest
        return result

    return clearance


def line_segments(edges):
    """Extract consecutive XY pairs without joining separate line parts."""
    coords, owner = shapely.get_coordinates(shapely.get_parts(edges), return_index=True)
    start = np.flatnonzero(owner[:-1] == owner[1:])
    return coords[start[:, None] + [0, 1]]


def grid_crossings(xy, lines, *, triangles=None):
    """Accept strict GPU hits and resolve uncertain face and segment pairs in GEOS."""
    grid = segment_grid.get()
    if grid is None or xy.dtype != np.float64 or lines.dtype != np.float64:
        return None
    count = len(xy) if triangles is None else len(triangles)
    if not (512 <= count <= 500000 and 1 <= len(lines) <= 500000):
        return None
    if triangles is not None and (
        xy.shape[1:] != (2,) or triangles.shape[1:] != (3,)
        or len(xy) > 2 * count or triangles.dtype.kind not in "iu"
        or triangles.min() < 0 or triangles.max() >= len(xy)
    ):
        return None
    xy = np.ascontiguousarray(xy)
    if not np.isfinite(xy).all() or not np.isfinite(lines).all():
        return None
    with grid(np.ascontiguousarray(lines.reshape(-1, 4))) as query:
        pairs = query(xy, faces=True, triangles=triangles)
    if pairs is None:
        return None
    rows, edges = pairs
    hits = np.zeros(count, dtype=bool)
    certain = edges == np.iinfo(np.uint32).max
    hits[rows[certain]] = True
    # Dense coincident boundaries can produce many unresolved pairs.
    pending = np.flatnonzero(~hits[rows])
    for start in range(0, len(pending), 16384):
        batch = pending[start:start + 16384]
        faces = rows[batch]
        corners = xy[faces if triangles is None else triangles[faces]]
        contact = shapely.intersects(face_polygons(corners), shapely.linestrings(lines[edges[batch]]))
        hits[faces[contact]] = True
    return hits
