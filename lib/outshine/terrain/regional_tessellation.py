"""View-adaptive sampling of the shared regional height field."""

from dataclasses import dataclass

import numpy as np

from outshine.geometry.triangulation import minimum_angle, split_edges
from outshine.terrain.ground_surface import terrain_triangles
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

    def edge_spans(self, endpoints):
        """Measure the visible portion of each edge in reference image pixels."""
        camera = (endpoints - self.eye) @ self.basis.T
        x, y, depth = np.moveaxis(camera, -1, 0)
        horizontal = depth * REFERENCE_HALF_FRAME[0]
        vertical = depth * REFERENCE_HALF_FRAME[1]
        # Clip in camera space before perspective division, including an edge
        # that starts behind the near plane or ends outside the image.
        planes = np.stack((
            depth - 0.05, horizontal + x * self.focal, horizontal - x * self.focal,
            vertical + y * self.focal, vertical - y * self.focal,
        ), axis=-1)
        start, end = planes.transpose(1, 0, 2)
        entering = (start < 0) & (end >= 0)
        leaving = (start >= 0) & (end < 0)
        crossings = np.divide(start, start - end, out=np.zeros_like(start), where=entering | leaving)
        first = np.where(entering, crossings, 0).max(axis=1)
        last = np.where(leaving, crossings, 1).min(axis=1)
        visible = ((start >= 0) | (end >= 0)).all(axis=1) & (first < last)
        origin, destination = camera[visible].transpose(1, 0, 2)
        clipped = origin[:, None] + np.column_stack((first[visible], last[visible]))[..., None] * (
            destination - origin
        )[:, None]
        pixels = self.focal * clipped[..., :2] / clipped[..., 2:]
        spans = np.zeros(len(endpoints))
        spans[visible] = np.linalg.norm(pixels[:, 1] - pixels[:, 0], axis=1)
        return spans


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


def stitch_tile_edges(vertices, quads, labels, edges):
    """Triangulate 2:1 transitions around the centre of each affected cell."""
    boundary_splits = {}
    inserted = []
    for column, axis, side, stations, heights in edges:
        along = 1 - axis
        corners = quads[:, [column, (column + 1) % 4]]
        border = np.flatnonzero((vertices[corners, axis] == side).all(axis=1))
        start, end = vertices[corners[border], along].T
        lo = np.searchsorted(stations, np.minimum(start, end) + 1e-8, side="right")
        hi = np.searchsorted(stations, np.maximum(start, end) - 1e-8, side="left")
        for i in np.flatnonzero(hi > lo):
            positions = np.arange(lo[i], hi[i])
            if start[i] > end[i]:
                positions = positions[::-1]
            points = np.full((len(positions), 3), side)
            points[:, along], points[:, 2] = stations[positions], heights[positions]
            first = len(vertices) + len(inserted)
            boundary_splits.setdefault(border[i], {})[column] = range(first, first + len(points))
            inserted.extend(points)

    regular = np.ones(len(quads), dtype=bool)
    transitions, transition_labels = [], []
    for row, splits in boundary_splits.items():
        quad = quads[row]
        boundary = []
        for column, vertex in enumerate(quad):
            boundary.append(vertex)
            boundary.extend(splits.get(column, ()))
        centre = len(vertices) + len(inserted)
        inserted.append(vertices[quad[[0, 2]]].mean(axis=0))
        transitions.append(np.column_stack((boundary, np.roll(boundary, -1), np.full(len(boundary), centre))))
        transition_labels.extend([labels[row]] * len(boundary))
        regular[row] = False
    triangles = terrain_triangles(quads[regular])
    materials = np.repeat(labels[regular], 2)
    if transitions:
        vertices = np.vstack((vertices, inserted))
        triangles = np.vstack((triangles, *transitions))
        materials = np.r_[materials, transition_labels]
    return vertices, triangles, materials


def projected_height_error(points, sampled, view):
    projected, _ = view.pixels(points)
    target, _ = view.pixels(sampled)
    return np.linalg.norm(target - projected, axis=1) / HEIGHT_ERROR_PX


def outer_edge_error(vertices, triangles, columns, pending, surface_height, view):
    """Probe edges that can become shared longest edges after bisection."""
    other = (columns[..., None] + (1, 2)) % 3
    edges = np.take_along_axis(triangles[..., EDGES], other[..., None], axis=2)
    endpoints = np.sort(edges, axis=-1).reshape(-1, 2)
    keys, inverse, counts = np.unique(
        endpoints[:, 0].astype(np.int64) * len(vertices) + endpoints[:, 1],
        return_inverse=True, return_counts=True,
    )
    pending_edges = inverse.reshape(-1, 4)[pending]
    probes = np.unique(pending_edges)
    # Both sides need an eligible pair to make the shorter edge splittable.
    probes = probes[counts[probes] == 2]
    a, b = np.divmod(keys[probes], len(vertices))
    points = (vertices[a] + vertices[b]) * 0.5
    sampled = points.copy()
    sampled[:, 2] = surface_height(points[:, :2])
    error = np.zeros(len(keys))
    error[probes] = projected_height_error(points, sampled, view)
    return error[pending_edges].max(axis=1)


def refine_regional_triangles(vertices, faces, labels, eligible, surface_height, view):
    """Refine fitted terrain using projected spacing and height residuals."""
    budget = EXTRA_FACES_PER_TILE // 2
    for level in range(BISECTION_LEVELS):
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
        direct_priority = np.maximum(span_score, projected_height_error(original, sampled, view))
        priority = direct_priority.copy()
        # A gully crossing the shorter edges can leave the current diagonal
        # flat. Open the pair so its children can resolve that height error.
        pending = np.flatnonzero(priority <= 1)
        if level + 1 < BISECTION_LEVELS and len(pending):
            error = outer_edge_error(
                vertices, faces[parents], columns, pending, surface_height, view,
            )
            priority[pending] = np.maximum(priority[pending], error)
        active = np.flatnonzero(priority > 1)
        if not len(active):
            break
        # A look-ahead split opens the topology at the current height.
        sampled[:, 2] = original[:, 2] + (sampled[:, 2] - original[:, 2]) * smoothstep(
            np.clip((direct_priority - 1) / 0.5, 0, 1)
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
        order = np.lexsort((-priority[active], direct_priority[active] <= 1))
        active = active[order[:budget]]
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
