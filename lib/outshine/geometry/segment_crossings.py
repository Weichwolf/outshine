"""Find segment contacts and strict point containment on terrain triangles."""

import numpy as np
import shapely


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
            shapely.polygons(triangles[uncertain]), shapely.linestrings(lines[uncertain]),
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


def triangle_parents(ground, source, samples):
    """Match polygonized cells to all strictly containing faces in tree order."""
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
