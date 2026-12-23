"""Select one vertical mirror for a bank of coplanar windows."""

from dataclasses import dataclass

import numpy as np

from .water_reflection import ReflectionPlane

# A reference capture costs a quarter-frame plus another geometry pass.
MIN_SCREEN_FRACTION = 0.01
BLOCK_SIZE = 16
PANE_TRAVEL_M = 16.


def _indices(faces):
    indices = np.asarray(faces)
    if indices.shape[1] == 4:
        indices = indices[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    return indices


def _triangles(vertices, faces):
    return np.asarray(vertices, dtype=float)[_indices(faces)]


@dataclass
class PaneIndex:
    """Keep vertical triangle geometry and orientation groups across camera steps."""

    vertices: np.ndarray
    indices: np.ndarray
    normals: np.ndarray
    area: np.ndarray
    centres: np.ndarray
    radius: np.ndarray
    groups: np.ndarray

    @classmethod
    def prepare(cls, vertices, faces):
        indices = _indices(faces)
        vertices = np.asarray(vertices)
        triangles = np.asarray(vertices[indices], dtype=float)
        a, b, c = triangles.transpose(1, 0, 2)
        normals = np.cross(b - a, c - a)
        area = np.linalg.norm(normals, axis=1)
        keep = abs(normals[:, 2]) < 1e-4 * area
        normals, area = normals[keep], area[keep]
        triangles = triangles[keep]
        centres = triangles.mean(axis=1)
        radius = np.linalg.norm(triangles - centres[:, None], axis=2).max(axis=1)
        # Vertical panes round to zero on Z. Pack the other two signed
        # components in [-1000, 1000] without sorting structured rows.
        x, y = np.rint(normals[:, :2] / area[:, None] * 1000).astype(np.int32).T
        _, groups = np.unique(x * 2001 + y, return_inverse=True)
        return cls(vertices, indices[keep], normals, area, centres, radius, groups)

    def significant(self, eye, focal):
        """Bound mirror area for every turn and eye within PANE_TRAVEL_M."""
        # _visible requires the centroid inside the frustum. Its distance
        # times the cosine of the diagonal half angle bounds its axial depth.
        # Subtract the triangle radius to bound all three corner depths.
        distance = np.linalg.norm(self.centres - eye, axis=1)
        cosine = focal / np.sqrt(focal**2 + 640**2 + 360**2)
        depth = (distance - PANE_TRAVEL_M) * cosine - self.radius
        # Perspective area is proportional to the scalar triple product
        # divided by the three axial depths. Rotation preserves the numerator.
        a = self.vertices[self.indices[:, 0]]
        volume = abs(((a - eye) * self.normals).sum(axis=1)) + self.area * PANE_TRAVEL_M
        score = volume * (focal**2 / (8 * 640 * 360)) / np.maximum(depth, .01)**3
        score[depth <= .01] = 1.
        # Every possible distance group is a subset of its normal group.
        # Keep the whole group in original order, including close ties.
        total = np.bincount(self.groups, weights=score)
        return self.indices[total[self.groups] >= .999 * MIN_SCREEN_FRACTION]


def _visible(triangles, projection):
    clip = triangles @ projection[:, :3].T + projection[:, 3]
    w = clip[:, :, 3]
    centre = clip.mean(axis=1)
    visible = (w.min(axis=1) > 0) & (abs(centre[:, :3]) < centre[:, 3:]).all(axis=1)
    return visible, clip[visible]


def _facing(triangles, eye):
    a, b, c = triangles.transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    area = np.linalg.norm(normals, axis=1)
    facing = ((eye - a) * normals).sum(axis=1) > 0
    keep = facing & (abs(normals[:, 2]) < 1e-4 * area)
    normals = normals[keep] / area[keep, None]
    distances = ((eye - a[keep]) * normals).sum(axis=1)
    # Group in camera space to avoid offset drift in distant world coordinates.
    keys = np.rint(np.column_stack((normals[:, :2] * 1000, distances * 20)))
    # Preserve lexicographic plane order for ties without sorting records.
    x, y, z = keys.T
    order = np.lexsort((z, y, x))
    group = np.empty_like(order)
    if len(order):
        adjacent = keys[order]
        changed = np.any(adjacent[1:] != adjacent[:-1], axis=1)
        group[order] = np.r_[0, changed.cumsum()]
    return keep, normals, distances, group


def _rank(clip, normals, distances, group, eye):
    if not len(group):
        return 0, None
    ndc = clip[:, :, :2] / clip[:, :, 3:]
    u, v = (ndc[:, 1:] - ndc[:, :1]).transpose(1, 0, 2)
    coverage = abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]) / 8
    scores = np.bincount(group, weights=coverage)
    # Preserve the first visible triangle for each quantized plane. A
    # hidden member of the same group may have a slightly different normal.
    present = np.flatnonzero(np.bincount(group))
    best = present[scores[present].argmax()]
    index = np.argmax(group == best)
    n = normals[index]
    return scores[best], ReflectionPlane(0, n, distances[index] - n @ eye)


def pane_candidate(vertices, faces, eye, projection):
    """For a single image, group only triangles inside the current camera."""
    if not len(faces):
        return 0, None
    triangles = _triangles(vertices, faces)
    visible, clip = _visible(triangles, projection)
    if not len(clip):
        return 0, None
    keep, normals, distances, group = _facing(triangles[visible], eye)
    return _rank(clip[keep], normals, distances, group, eye)


@dataclass(frozen=True, slots=True)
class PaneBank:
    """Keep the origin groups for turns and all pane orientations for travel."""

    origin: np.ndarray
    lower: np.ndarray
    upper: np.ndarray
    vertices: np.ndarray
    faces: np.ndarray
    triangles: np.ndarray
    normals: np.ndarray
    distances: np.ndarray
    group: np.ndarray
    centres: np.ndarray
    extent: float

    @classmethod
    def prepare(cls, vertices, faces, eye):
        triangles = _triangles(vertices, faces)
        keep, normals, distances, group = _facing(triangles, eye)
        # Nearby faces usually belong to one facade. Bound their centroids
        # in input order so a move across a pane can reveal its other side.
        centres = triangles.mean(axis=1)
        # Include both triangle centroids of each quad in the same block.
        faces = np.asarray(faces)
        starts = np.arange(0, len(faces), BLOCK_SIZE)
        if faces.shape[1] == 4:
            starts *= 2
        lower = np.minimum.reduceat(centres, starts, axis=0)
        upper = np.maximum.reduceat(centres, starts, axis=0)
        return cls(
            np.array(eye), lower, upper, np.asarray(vertices, dtype=float), faces,
            triangles[keep], normals, distances, group, centres[keep],
            float(np.max(np.abs(triangles), initial=0)),
        )

    def candidate(self, eye, projection):
        # Linear projection commutes with the centroid. Allow rounding in
        # both orders, then repeat the original corner test for survivors.
        scale = self.extent * np.abs(projection[:, :3]).sum(axis=1) + np.abs(projection[:, 3])
        guard = 64 * np.finfo(float).eps * (1 + scale.max())
        if not np.array_equal(eye, self.origin):
            # Only the eye-independent bounds survive a translation. Test
            # the extreme corner against each clip plane before projecting
            # individual triangles and regrouping the visible panes.
            projection = np.asarray(projection, dtype=float)
            planes = np.concatenate((projection[3] + projection[:3], projection[3] - projection[:3]))
            axes = planes[:, :3].T
            high = self.upper @ np.maximum(axes, 0) + self.lower @ np.minimum(axes, 0)
            keep = np.all(high + planes[:, 3] >= -guard, axis=1)
            if not keep.any():
                return 0, None
            rows = np.repeat(keep, BLOCK_SIZE)[:len(self.faces)]
            return pane_candidate(self.vertices, self.faces[rows], eye, projection)
        centres = self.centres @ projection[:, :3].T + projection[:, 3]
        x, y, z, w = centres.T
        rows = np.flatnonzero(np.maximum(np.maximum(abs(x), abs(y)), abs(z)) <= w + guard)
        if not len(rows):
            return 0, None
        visible, clip = _visible(self.triangles[rows], projection)
        rows = rows[visible]
        return _rank(clip, self.normals[rows], self.distances[rows], self.group[rows], eye)
