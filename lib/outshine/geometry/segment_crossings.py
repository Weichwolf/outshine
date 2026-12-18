"""Find terrain triangles intersecting line segments, including boundary contacts."""

import numpy as np
import shapely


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


def _block_pairs(blocks, segments, budget):
    # Scattered triangles can give every block a tile-wide envelope.
    # Limit even the first query before falling back to the face index.
    index = shapely.STRtree(segments)
    batch = max(1, (1 << 21) // len(segments))
    pairs = []
    for first in range(0, len(blocks), batch):
        rows = index.query(blocks[first:first + batch], predicate="intersects")
        budget -= rows.shape[1]
        if budget < 0:
            return None
        rows[0] += first
        pairs.append(rows)
    return np.concatenate(pairs, axis=1)


def crossing_mask(xy, lines, segments):
    """Index adjacent runs and expand only touched blocks into candidate pairs."""
    width = 8
    flat = xy.reshape(-1, 2)
    starts = np.arange(0, len(flat), 3 * width)
    low = np.column_stack([np.minimum.reduceat(axis, starts) for axis in flat.T])
    high = np.column_stack([np.maximum.reduceat(axis, starts) for axis in flat.T])
    blocks = shapely.box(*low.T, *high.T)
    pairs = _block_pairs(blocks, segments, 2 * len(xy))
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
