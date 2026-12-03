"""View-adaptive sampling of the shared regional height field."""

from dataclasses import dataclass

import numpy as np

from outshine.geometry.triangulation import split_edges
from outshine.water.shore_grade import smoothstep

EDGES = np.array(((0, 1), (1, 2), (2, 0)))
REFERENCE_HALF_FRAME = np.array((640.0, 360.0))
EDGE_TARGET_PX = 28.0
HEIGHT_ERROR_PX = 0.75
EXTRA_FACES_PER_TILE = 48_000
BISECTION_LEVELS = 4


@dataclass(frozen=True, slots=True)
class TerrainProjection:
    eye: np.ndarray
    basis: np.ndarray
    focal: float

    @classmethod
    def from_view(cls, eye, look, focal):
        right = np.cross(look, [0.0, 0.0, 1.0])
        right /= np.linalg.norm(right)
        return cls(eye, np.stack((right, np.cross(right, look), look)), focal)

    def pixels(self, xyz):
        view = (xyz - self.eye) @ self.basis.T
        depth = view[..., 2]
        return view[..., :2] * (self.focal / np.maximum(depth, 0.05))[..., None], depth


def shared_longest_edges(vertices, faces, eligible):
    """Find interior longest-edge pairs so every split has two conforming parents."""
    rows = np.flatnonzero(eligible)
    candidates = faces[rows][:, EDGES]
    xy = vertices[candidates, :2]
    length2 = ((xy[:, :, 1] - xy[:, :, 0]) ** 2).sum(axis=2)
    columns = length2.argmax(axis=1)
    edges = np.sort(candidates[np.arange(len(rows)), columns], axis=1)
    keys = edges[:, 0].astype(np.int64) * len(vertices) + edges[:, 1]
    order = np.argsort(keys, kind="stable")
    _, starts, counts = np.unique(keys[order], return_index=True, return_counts=True)
    pairs = order[starts[counts == 2, None] + np.arange(2)]
    return edges[pairs[:, 0]], rows[pairs], columns[pairs]


def minimum_angle(triangles):
    """Return the smallest angle of each metric 3D triangle in radians."""
    first = np.roll(triangles, 1, axis=-2) - triangles
    second = np.roll(triangles, -1, axis=-2) - triangles
    return np.arctan2(
        np.linalg.norm(np.cross(first, second), axis=-1),
        (first * second).sum(axis=-1),
    ).min(axis=-1)


def join_tile_edge(vertices, faces, labels, axis, side, stations, heights):
    """Insert the common height samples into the triangles along one tile edge."""
    along = 1 - axis
    xy = vertices[:, :2]
    on_edge = xy[:, axis] == side
    border = np.flatnonzero(on_edge[faces].sum(axis=1) == 2)
    boundary = faces[border]
    column = on_edge[boundary].argmin(axis=1)
    order = (column[:, None] + [1, 2, 0]) % 3
    a, b, opposite = np.take_along_axis(boundary, order, axis=1).T
    start, end = xy[a, along], xy[b, along]
    lo = np.searchsorted(stations, np.minimum(start, end) + 1e-8, side="right")
    hi = np.searchsorted(stations, np.maximum(start, end) - 1e-8, side="left")
    inserted, replacements, parents = [], [], []
    keep = np.ones(len(faces), dtype=bool)
    next_vertex = len(vertices)
    for i in np.flatnonzero(hi > lo):
        positions = np.arange(lo[i], hi[i])
        if start[i] > end[i]:
            positions = positions[::-1]
        points = np.full((len(positions), 3), side)
        points[:, along], points[:, 2] = stations[positions], heights[positions]
        ids = np.r_[a[i], np.arange(next_vertex, next_vertex + len(points)), b[i]]
        next_vertex += len(points)
        inserted.append(points)
        replacements.append(np.column_stack((ids[:-1], ids[1:], np.full(len(ids) - 1, opposite[i]))))
        parents.append(np.full(len(ids) - 1, border[i]))
        keep[border[i]] = False
    if not inserted:
        return vertices, faces, labels
    return (
        np.vstack((vertices, *inserted)),
        np.vstack((faces[keep], *replacements)),
        np.r_[labels[keep], labels[np.concatenate(parents)]],
    )


def refine_regional_triangles(vertices, faces, labels, eligible, surface_height, view):
    """Refine fitted terrain using projected spacing and height residuals."""
    budget = EXTRA_FACES_PER_TILE // 2
    for _ in range(BISECTION_LEVELS):
        screen, depth = view.pixels(vertices)
        projected = screen[faces]
        # Leave a margin for features that cross the image boundary.
        margin = 1.25 * REFERENCE_HALF_FRAME
        around_view = ((projected.min(axis=1) <= margin) & (
            projected.max(axis=1) >= -margin
        )).all(axis=1)
        visible = eligible & around_view & (depth[faces] > 0.05).all(axis=1)
        edges, parents, columns = shared_longest_edges(vertices, faces, visible)
        if not len(edges):
            break

        pixel_edges = projected[parents]
        spans = np.linalg.norm(pixel_edges - np.roll(pixel_edges, 1, axis=2), axis=-1)
        span_score = spans.max(axis=(1, 2)) / EDGE_TARGET_PX
        original = vertices[edges].mean(axis=1)
        sampled = original.copy()
        sampled[:, 2] = surface_height(sampled[:, :2])
        original_pixel, _ = view.pixels(original)
        sampled_pixel, _ = view.pixels(sampled)
        error_score = np.linalg.norm(sampled_pixel - original_pixel, axis=1) / HEIGHT_ERROR_PX
        priority = np.maximum(span_score, error_score)
        active = np.flatnonzero(priority > 1)
        if not len(active):
            break
        sampled[:, 2] = original[:, 2] + (sampled[:, 2] - original[:, 2]) * smoothstep(
            np.clip((priority - 1) / 0.5, 0, 1)
        )

        parent_faces = vertices[faces[parents[active]]]
        middle = np.broadcast_to(sampled[active, None, :], parent_faces.shape[:-2] + (3,))
        left, right = parent_faces.copy(), parent_faces.copy()
        groups = np.arange(len(active))[:, None]
        parents_in_pair = np.arange(2)
        left[groups, parents_in_pair, columns[active]] = middle
        right[groups, parents_in_pair, (columns[active] + 1) % 3] = middle
        floor = np.minimum(minimum_angle(parent_faces), np.deg2rad(30))
        shape_ok = np.minimum(minimum_angle(left), minimum_angle(right)) >= floor - 1e-7
        active = active[shape_ok.all(axis=1)]
        active = active[np.argsort(-priority[active], kind="stable")[:budget]]
        if not len(active):
            break

        marked = np.zeros((len(faces), 3), dtype=bool)
        marked[parents[active], columns[active]] = True
        refined, faces, ancestor = split_edges(vertices, faces, marked, return_parents=True)
        # split_edges emits its new vertices in ascending endpoint order.
        order = np.lexsort((edges[active, 1], edges[active, 0]))
        refined[len(vertices):, 2] = sampled[active[order], 2]
        vertices, labels, eligible = refined, labels[ancestor], eligible[ancestor]
        budget -= len(active)
        if budget == 0:
            break
    return vertices, faces, labels
