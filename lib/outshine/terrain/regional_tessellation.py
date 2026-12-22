"""View-adaptive sampling of the shared regional height field."""

from dataclasses import dataclass

import numpy as np

from outshine.geometry.mesh_crop import INVALID_XY, window_codes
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


def _paired_edges(keys):
    """Return the two occurrences of each manifold edge in sorted key order."""
    order = np.argsort(keys, kind="stable")
    ordered = keys[order]
    starts = np.flatnonzero(np.r_[True, ordered[1:] != ordered[:-1], True])
    return order[starts[:-1][np.diff(starts) == 2, None] + np.arange(2)]


def shared_longest_edges(vertices, faces, eligible):
    """Find interior longest-edge pairs so every split has two conforming parents."""
    rows = np.flatnonzero(eligible)
    corners = faces[rows]
    xy = vertices[corners, :2]
    length2 = ((xy - np.roll(xy, -1, axis=1)) ** 2).sum(axis=2)
    columns = length2.argmax(axis=1)
    edges = np.sort(np.take_along_axis(corners, EDGES[columns], axis=1), axis=1)
    keys = edges[:, 0].astype(np.int64) * len(vertices) + edges[:, 1]
    pairs = _paired_edges(keys)
    return edges[pairs[:, 0]], rows[pairs], columns[pairs]


def block_distances(x, y, radius, focal, reservations):
    """Bound each complete block from every eye in the local square."""
    west, east = x[:-2:2], x[2::2]
    north, south = y[:-2:2], y[2::2]
    dx = np.maximum(0, np.maximum(west - radius, -east - radius))
    dy = np.maximum(0, np.maximum(south - radius, -north - radius))
    distance = np.hypot(dx[None, :], dy[:, None])
    span = 2 * np.hypot(np.diff(x).max(), -np.diff(y).min())
    # The local cut inserts extra stations. The plane tests below require
    # the middle sample to bisect each side.
    regular_x = abs(x[1:-1:2] - (west + east) * .5) < 1e-8
    regular_y = abs(y[1:-1:2] - (north + south) * .5) < 1e-8
    allowed = regular_x[None, :] & regular_y[:, None]
    allowed &= distance * EDGE_TARGET_PX >= span * focal
    # Keep whole parent planes under bridge approaches and their earthworks.
    for left, bottom, right, top in reservations:
        columns = (west <= right) & (east >= left)
        rows = (south <= top) & (north >= bottom)
        allowed[np.ix_(rows, columns)] = False
    return np.where(allowed, distance, 0.)


def compact_grid(vertices, cells, labels, protected, shore, distance, focal, edges, *, outside=None):
    """Merge flat 2x2 blocks, retaining tile edges and the local cut."""
    height, width = labels.shape
    stride = width + 1
    # An inserted station can leave an unpaired last row or column.
    rows, cols = height - height % 2, width - width % 2
    grid = vertices.reshape(height + 1, stride, 3)
    z = grid[:rows + 1, :cols + 1, 2]
    # Compare the fine samples with the two planes sharing the NW-SE
    # diagonal. Both the original and transition faces stay within half
    # the error budget of these planes.
    limit = HEIGHT_ERROR_PX * distance / (2 * focal)
    nw, sw = z[:-2:2, :-2:2], z[2::2, :-2:2]
    se, ne = z[2::2, 2::2], z[:-2:2, 2::2]
    merge = (distance > 0) & (abs(z[1::2, 1::2] - (nw + se) * .5) <= limit)
    for samples, a, b in (
        (z[1::2, :-2:2], nw, sw), (z[2::2, 1::2], sw, se),
        (z[1::2, 2::2], se, ne), (z[:-2:2, 1::2], ne, nw),
    ):
        merge &= abs(samples - (a + b) * .5) <= limit
    merge[[0, -1], :] = False
    merge[:, [0, -1]] = False
    materials = labels[:rows:2, :cols:2]
    for i, j in ((0, 0), (0, 1), (1, 0), (1, 1)):
        part = np.s_[i:rows:2, j:cols:2]
        merge &= (labels[part] == materials) & ~protected[part]
        if outside is not None:
            merge &= outside[part]
    centres = cells[:rows:2, :cols:2, 2]
    if shore.contacts:
        radius = np.hypot(np.diff(grid[0, :, 0]).max(), -np.diff(grid[:, 0, 1]).min())
        bank = shore.bank_blocks(vertices[centres.ravel(), :2], radius)
        merge.flat[bank] = False

    # At a transition retain the original centre. Split only the sides
    # shared with fine neighbours so both meshes use the same stations.
    neighbours = np.stack((
        np.roll(merge, 1, 1), np.roll(merge, -1, 0),
        np.roll(merge, -1, 1), np.roll(merge, 1, 0),
    ), axis=-1)
    coarse = merge & neighbours.all(axis=-1)
    transition = merge & ~coarse
    fine = np.ones_like(labels, dtype=bool) if outside is None else outside.copy()
    fine[:rows, :cols] &= ~merge.repeat(2, axis=0).repeat(2, axis=1)
    offsets = np.array([-stride - 1, stride - 1, stride + 1, 1 - stride])
    quads = np.vstack((cells[fine], centres[coarse, None] + offsets))
    base = np.concatenate((labels[fine], materials[coarse]))
    vertices, faces, base = stitch_tile_edges(vertices, quads, base, edges)
    if not transition.any():
        return vertices, faces, base

    centre = centres[transition]
    corners = centre[:, None] + offsets
    a, b = corners, np.roll(corners, -1, axis=1)
    mid = (a + b) // 2
    split = ~neighbours[transition]
    first = np.stack((a, np.where(split, mid, b), np.broadcast_to(centre[:, None], a.shape)), axis=-1)
    row, col = np.nonzero(split)
    second = np.column_stack((mid[row, col], b[row, col], centre[row]))
    names = materials[transition]
    return (
        vertices, np.vstack((faces, first.reshape(-1, 3), second)),
        np.concatenate((base, np.repeat(names, 4), names[row])),
    )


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


class _EdgeHeights:
    """Reuse raw midpoint heights for persistent edges of one fitted tile."""

    def __init__(self, surface_height, stride):
        self.surface_height = surface_height
        self.stride = stride
        self.previous = []
        self.current = []

    def next_level(self):
        self.previous, self.current = self.current, []

    def sample(self, vertices, keys):
        """Sample sorted endpoint keys before any view-dependent height blend."""
        # Bisection appends vertices. The old endpoints and their midpoint
        # stay fixed even when a shorter edge becomes a longest edge.
        a, b = np.divmod(keys, self.stride)
        points = (vertices[a] + vertices[b]) * 0.5
        sampled = points.copy()
        missing = np.arange(len(keys))
        for prior, heights in self.previous:
            if not len(prior) or not len(missing):
                continue
            index = np.minimum(np.searchsorted(prior, keys[missing]), len(prior) - 1)
            found = prior[index] == keys[missing]
            sampled[missing[found], 2] = heights[index[found]]
            missing = missing[~found]
        if len(missing):
            sampled[missing, 2] = self.surface_height(points[missing, :2])
        self.current.append((keys, sampled[:, 2].copy()))
        return points, sampled


def outer_edge_error(vertices, triangles, columns, pending, heights, view):
    """Probe edges that can become shared longest edges after bisection."""
    # Each triangle contributes the two edges joining the opposite vertex
    # to the ends of its longest edge.
    row = np.arange(triangles.shape[0] * 2)
    corners = triangles.reshape(-1, 3)
    column = columns.ravel()
    opposite = corners[row, column - 1, None]
    ends = corners[row[:, None], EDGES[column]]
    keys = np.minimum(opposite, ends).astype(np.int64) * heights.stride + np.maximum(opposite, ends)
    keys = keys.ravel()
    pairs = _paired_edges(keys)
    # Each longest-edge pair contributed four shorter edges.
    owners = pairs // 4
    needed = np.zeros(len(triangles), dtype=bool)
    needed[pending] = True
    probe = needed[owners].any(axis=1)
    points, sampled = heights.sample(vertices, keys[pairs[probe, 0]])
    error = np.zeros(len(triangles))
    np.maximum.at(error, owners[probe], projected_height_error(points, sampled, view)[:, None])
    return error[pending]


def refine_regional_triangles(
    vertices, faces, labels, eligible, surface_height, view, *, movable=None,
):
    """Refine fitted terrain using projected spacing and height residuals."""
    budget = EXTRA_FACES_PER_TILE // 2
    heights = _EdgeHeights(surface_height, len(vertices) + budget)
    for level in range(BISECTION_LEVELS):
        screen, depth = view.pixels(vertices)
        # Classify each vertex once. Reject faces behind the near plane or
        # entirely beyond any one side of the padded reference frame.
        margin = 1.25 * REFERENCE_HALF_FRAME
        codes = window_codes(screen, -margin, margin)
        codes[~(depth > 0.05)] = INVALID_XY
        a, b, c = codes[faces.T]
        visible = eligible & ((a & b & c) == 0) & ((a | b | c) < INVALID_XY)
        if not visible.any():
            break
        if level == 0 and movable is not None:
            # A split requires two visible parents. Only their candidate
            # vertices need the exact route, bank and seam exclusion tests.
            used = np.zeros(len(vertices), dtype=bool)
            used[faces[visible]] = True
            allowed = np.zeros_like(used)
            allowed[used] = movable(vertices[used, :2])
            eligible = visible & allowed[faces].all(axis=1)
            visible = eligible
        edges, parents, columns = shared_longest_edges(vertices, faces, visible)
        if not len(edges):
            break

        pixel_edges = screen[faces[parents]]
        spans = np.linalg.norm(pixel_edges - np.roll(pixel_edges, 1, axis=2), axis=-1)
        span_score = spans.max(axis=(1, 2)) / EDGE_TARGET_PX
        keys = edges[:, 0].astype(np.int64) * heights.stride + edges[:, 1]
        original, sampled = heights.sample(vertices, keys)
        direct_priority = np.maximum(span_score, projected_height_error(original, sampled, view))
        priority = direct_priority.copy()
        # A gully crossing the shorter edges can leave the current diagonal
        # flat. Open the pair so its children can resolve that height error.
        pending = np.flatnonzero(priority <= 1)
        if level + 1 < BISECTION_LEVELS and len(pending):
            error = outer_edge_error(
                vertices, faces[parents], columns, pending, heights, view,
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
        heights.next_level()
        budget -= len(active)
        if budget == 0:
            break
    return vertices, faces, labels
