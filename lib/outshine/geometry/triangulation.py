"""Split triangle edges at existing interface vertices; preserve coordinates and faces."""

from itertools import pairwise
from typing import NamedTuple

import numpy as np
import shapely

TRIANGLE_EDGES = ((0, 1), (1, 2), (2, 0))

# Each pattern splits the selected AB, BC and CA edges of an ordered triangle.
EDGE_SPLITS = (
    ((0, 1, 2),),
    ((0, 3, 2), (3, 1, 2)),
    ((0, 1, 4), (0, 4, 2)),
    ((3, 1, 4), (0, 3, 2), (3, 4, 2)),
    ((0, 1, 5), (5, 1, 2)),
    ((0, 3, 5), (3, 1, 2), (3, 2, 5)),
    ((5, 4, 2), (0, 1, 4), (0, 4, 5)),
    ((0, 3, 5), (3, 1, 4), (5, 4, 2), (3, 4, 5)),
)
TWO_EDGE_ALTERNATIVES = {
    3: ((3, 1, 4), (0, 3, 4), (0, 4, 2)),
    5: ((0, 3, 5), (3, 1, 5), (1, 2, 5)),
    6: ((5, 4, 2), (0, 1, 5), (1, 4, 5)),
}


class TriangleEdgeIndex(NamedTuple):
    pairs: np.ndarray
    edges: np.ndarray
    counts: np.ndarray


def _edge_keys(vertices, faces):
    other = faces[:, [1, 2, 0]]
    return np.minimum(faces, other).astype(np.int64) * len(vertices) + np.maximum(faces, other)


def triangle_edge_index(vertices, faces):
    keys = _edge_keys(vertices, faces)
    unique, indices, counts = np.unique(keys, return_inverse=True, return_counts=True)
    return TriangleEdgeIndex(
        np.column_stack(np.divmod(unique, len(vertices))),
        indices.reshape(keys.shape),
        counts,
    )


def minimum_angle(triangles):
    """Return the smallest angle of each metric 3D triangle in radians."""
    first = np.roll(triangles, 1, axis=-2) - triangles
    second = np.roll(triangles, -1, axis=-2) - triangles
    return np.arctan2(
        np.linalg.norm(np.cross(first, second), axis=-1),
        (first * second).sum(axis=-1),
    ).min(axis=-1)


def _cross_xy(a, b):
    return a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]


def _diagonal_height_difference(vertices, corners, along, across):
    a, b, c, d = vertices[corners, 2].T
    return np.abs(a + along * (b - a) - (c + across * (d - c)))


def _acute_area(triangles, angles, target):
    a, b, c = np.moveaxis(triangles, -2, 0)
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=-1)
    return (area * (angles < target)).sum(axis=1)


def _paired_edges(vertices, faces):
    """Keep only two-sided edges in key order, with the first incident face first."""
    keys = _edge_keys(vertices, faces).ravel()
    order = np.argsort(keys, kind="stable")
    sorted_keys = keys[order]
    starts = np.r_[0, np.flatnonzero(sorted_keys[1:] != sorted_keys[:-1]) + 1, len(keys)]
    pairs = starts[:-1][np.diff(starts) == 2]
    return np.divmod(order[pairs[:, None] + [0, 1]], 3)


def improve_terrain_diagonals(fitted, surface, faces, material, eligible, height_tolerance_m):
    """Improve displaced terrain angles with a bounded change to the height field."""
    adjacent, side = _paired_edges(fitted, faces)
    left, right = adjacent.T
    changed = (fitted[faces, 2] != surface[faces, 2]).any(axis=1)
    compatible = eligible[left] & eligible[right] & (material[left] == material[right])
    compatible &= changed[left] | changed[right]
    adjacent, side = adjacent[compatible], side[compatible]
    left, right = adjacent.T
    i, j = side.T
    a, b = faces[left, i], faces[left, (i + 1) % 3]
    c, d = faces[left, (i + 2) % 3], faces[right, (j + 2) % 3]
    corners = np.column_stack((a, b, c, d))
    pa, pb, pc, pd = fitted[corners, :2].transpose(1, 0, 2)
    old, new = pb - pa, pd - pc
    determinant = _cross_xy(old, new)
    nonparallel = abs(determinant) > 1e-12
    along = np.divide(_cross_xy(pc - pa, new), determinant, where=nonparallel,
                      out=np.zeros_like(determinant))
    across = np.divide(_cross_xy(pc - pa, old), determinant, where=nonparallel,
                       out=np.zeros_like(determinant))
    convex = (along > 1e-6) & (along < 1 - 1e-6) & (across > 1e-6) & (across < 1 - 1e-6)
    opposite = (faces[right, j] == b) & (faces[right, (j + 1) % 3] == a)
    # Both height fields are piecewise planar. Their maximum difference
    # within this quad occurs at the intersection of the two diagonals.
    allowed = convex & opposite
    for vertices in (fitted, surface):
        allowed &= _diagonal_height_difference(vertices, corners, along, across) <= height_tolerance_m
    adjacent = adjacent[allowed]
    # A face can border three candidate diagonals. Measure it once, then
    # construct alternatives only for pairs containing an acute triangle.
    needed = np.zeros(len(faces), dtype=bool)
    needed[adjacent] = True
    measured = minimum_angle(surface[faces[needed]])
    angles = np.empty(len(faces), dtype=measured.dtype)
    angles[needed] = measured
    target = np.deg2rad(30)
    before = angles[adjacent]
    acute = before.min(axis=1) < target
    if not acute.any():
        return faces
    adjacent, before = adjacent[acute], before[acute]
    a, b, c, d = corners[allowed][acute].T
    alternative = np.stack((np.column_stack((c, a, d)), np.column_stack((c, d, b))), axis=1)
    revised = surface[alternative]
    after = minimum_angle(revised)
    gain = after.min(axis=1) - before.min(axis=1)
    rows = np.flatnonzero(gain > np.deg2rad(0.15))
    if not len(rows):
        return faces
    old_area = _acute_area(surface[faces[adjacent[rows]]], before[rows], target)
    new_area = _acute_area(revised[rows], after[rows], target)
    candidates = rows[new_area <= old_area + 1e-8]
    if not len(candidates):
        return faces

    # Nonoverlapping flips retain the stated tolerance across the whole
    # surface. Give the larger improvements priority at a shared face.
    order = candidates[np.argsort(-gain[candidates], kind="stable")]
    priority = np.arange(len(order))
    best = np.full(len(faces), len(order))
    np.minimum.at(best, adjacent[order].ravel(), np.repeat(priority, 2))
    chosen = order[(best[adjacent[order]] == priority[:, None]).all(axis=1)]
    result = faces.copy()
    result[adjacent[chosen]] = alternative[chosen]
    return result


def split_boundary_edges(samples, faces, split):
    """Insert ordered samples on boundary edges, carrying vertex fields."""
    if not split:
        return samples, faces
    keep = np.ones(len(faces), dtype=bool)
    added, panels = [], []
    offset = len(samples)
    for row, insertions in split.items():
        keep[row] = False
        perimeter = []
        for slot, corner in enumerate(faces[row]):
            perimeter.append(corner)
            if slot in insertions:
                points = insertions[slot]
                perimeter.extend(range(offset, offset + len(points)))
                added.append(points)
                offset += len(points)
        if len(insertions) == 1:
            opposite = faces[row, (next(iter(insertions)) + 2) % 3]
            pivot = perimeter.index(opposite)
            rim = perimeter[pivot + 1:] + perimeter[:pivot]
            panels.extend((opposite, a, b) for a, b in pairwise(rim))
        else:
            added.append(samples[faces[row]].mean(axis=0, keepdims=True))
            panels.extend((offset, a, b) for a, b in zip(perimeter, perimeter[1:] + perimeter[:1]))
            offset += 1
    return np.vstack((samples, *added)), np.vstack((faces[keep], panels))


def split_edges(vertices, faces, active, *, return_parents=False, prefer_compact=False):
    """Bisect marked edges, sharing each new midpoint with adjacent faces."""
    edges = np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]], axis=-1)
    length = len(vertices)
    ids = edges[..., 0].astype(np.int64) * length + edges[..., 1]
    split = np.unique(ids[active])
    if not len(split):
        return (vertices, faces, np.arange(len(faces))) if return_parents else (vertices, faces)
    lookup = np.searchsorted(split, ids)
    present = split[np.minimum(lookup, len(split) - 1)] == ids
    edge_vertices = np.column_stack(divmod(split, length))
    return _split_panels(vertices, faces, edge_vertices, lookup, present, return_parents, prefer_compact)


def split_indexed_edges(vertices, faces, index, selected, *, return_parents=False):
    """Bisect selected unique edges in index order, preferring compact triangles."""
    pairs, edges, _ = index
    # The index already orders endpoint pairs as split_edges would. Assign
    # midpoint offsets directly, including both occurrences of a shared edge.
    offsets = np.cumsum(selected) - 1
    return _split_panels(
        vertices, faces, pairs[selected], offsets[edges], selected[edges], return_parents, True,
    )


def _split_panels(vertices, faces, edge_vertices, lookup, present, return_parents, prefer_compact):
    nodes = np.column_stack((faces, len(vertices) + lookup))
    state = present @ [1, 2, 4]
    midpoints = vertices[edge_vertices].mean(axis=1)
    points = np.vstack((vertices, midpoints))
    spatial = points[:, :3]
    if prefer_compact and spatial.shape[1] == 2:
        spatial = np.column_stack((spatial, np.zeros(len(points))))
    panels = []
    for mask, pattern in enumerate(EDGE_SPLITS):
        parents = nodes[state == mask]
        triangles = parents[:, pattern]
        if prefer_compact and mask in TWO_EDGE_ALTERNATIVES and len(triangles):
            alternate = parents[:, TWO_EDGE_ALTERNATIVES[mask]]
            angle = minimum_angle(spatial[triangles]).min(axis=1)
            alt_angle = minimum_angle(spatial[alternate]).min(axis=1)
            better = alt_angle > angle + 1e-8
            triangles[better] = alternate[better]
        panels.append(triangles.reshape(-1, 3))
    mesh = points, np.concatenate(panels)
    if not return_parents:
        return mesh
    parents = np.concatenate([
        np.repeat(np.flatnonzero(state == mask), len(pattern))
        for mask, pattern in enumerate(EDGE_SPLITS)
    ])
    return *mesh, parents


def _interface_candidates(tree, vertices, tolerance, maximum):
    if maximum is None:
        return tree.query(
            shapely.points(vertices), predicate="dwithin", distance=tolerance
        )
    if type(maximum) is not int or maximum < 0:
        raise ValueError("nonnegative interface candidate cap required")
    parts, counted, start = [], 0, 0
    edges = len(tree.geometries)
    while start < len(vertices):
        batch = min(256, len(vertices) - start, (maximum - counted) // max(1, edges))
        if batch == 0:
            raise ValueError("interface candidate budget exhausted")
        pairs = tree.query(
            shapely.points(vertices[start : start + batch]),
            predicate="dwithin",
            distance=tolerance,
        )
        pairs[0] += start
        parts.append(pairs)
        counted += pairs.shape[1]
        start += batch
    return np.concatenate(parts, axis=1) if parts else np.empty((2, 0), dtype=np.intp)


def conform_triangles(
    vertices: np.ndarray,
    indices: np.ndarray,
    *,
    max_candidates: int | None = None,
    max_faces: int | None = None,
) -> tuple[np.ndarray, dict[str, int]]:
    vertices, indices = np.asarray(vertices, dtype=float), np.asarray(indices)
    if vertices.ndim != 2 or vertices.shape[1] != 2 or not np.isfinite(vertices).all():
        raise ValueError("finite Nx2 interface vertices required")
    if indices.ndim != 2 or indices.shape[1] != 3 or indices.dtype.kind not in "iu":
        raise ValueError("Mx3 integer triangle indices required")
    if len(indices) and (indices.min() < 0 or indices.max() >= len(vertices)):
        raise ValueError("triangle index outside the vertex array")
    if max_faces is not None and (
        type(max_faces) is not int or max_faces < len(indices)
    ):
        raise ValueError("interface face budget exhausted")
    edges = np.concatenate([indices[:, [0, 1]], indices[:, [1, 2]], indices[:, [2, 0]]])
    edges = np.unique(np.sort(edges, axis=1), axis=0)
    tolerance = (
        64 * np.finfo(float).eps * max(1.0, float(np.abs(vertices).max(initial=0)))
    )
    tree = shapely.STRtree(shapely.linestrings(vertices[edges]))
    pairs = _interface_candidates(tree, vertices, tolerance, max_candidates)
    splits = {}
    for point, edge in pairs.T:
        a, b = edges[edge]
        if point in (a, b):
            continue
        delta = vertices[b] - vertices[a]
        length = delta @ delta
        if length <= 0:
            continue
        station = float((vertices[point] - vertices[a]) @ delta / length)
        if 0 < station < 1:
            splits.setdefault((int(a), int(b)), []).append((station, int(point)))
    if not splits:
        return indices, {"split_edges": 0, "added_triangles": 0}
    splits = {e: [p for _, p in sorted(set(values))] for e, values in splits.items()}
    output = []
    for original in indices:
        faces = [tuple(map(int, original))]
        for a, b in zip(original, np.roll(original, -1)):
            key = tuple(sorted((int(a), int(b))))
            if key not in splits:
                continue
            points = splits[key] if a < b else splits[key][::-1]
            owner = next((i for i, f in enumerate(faces) if a in f and b in f), None)
            if owner is None:
                raise ValueError("interface split lost its incident triangle")
            opposite = next((p for p in faces[owner] if p not in (a, b)), None)
            if opposite is None or opposite in points:
                raise ValueError("interface split meets the opposite triangle corner")
            chain = [int(a), *points, int(b)]
            faces[owner : owner + 1] = [(u, v, opposite) for u, v in pairwise(chain)]
        if max_faces is not None and len(output) + len(faces) > max_faces:
            raise ValueError("interface face budget exhausted")
        output.extend(faces)
    result = np.array(output, dtype=indices.dtype)
    return result, {
        "split_edges": len(splits),
        "added_triangles": len(result) - len(indices),
    }


def refine_near_surface(vertices, faces, eye):
    """Resolve surface variations near the observer on the fitted road surface."""
    for _ in range(5):
        start = vertices[faces, :2]
        end = start[:, [1, 2, 0]]
        midpoints = (start + end) * 0.5
        distance = np.linalg.norm(midpoints - eye[:2], axis=2)
        lengths = np.linalg.norm(end - start, axis=2)
        # Increase the spacing smoothly outside the near range.
        spacing = 0.22 + 0.07 * np.maximum(distance - 17.0, 0)
        active = (lengths > spacing) & (distance < 32.0 + 0.5 * lengths)
        if not active.any():
            break
        vertices, faces = split_edges(vertices, faces, active)
    return vertices, faces
