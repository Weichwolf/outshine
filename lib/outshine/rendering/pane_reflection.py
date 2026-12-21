"""Select one vertical mirror for a bank of coplanar windows."""

from dataclasses import dataclass

import numpy as np

from .water_reflection import ReflectionPlane

# A reference capture costs a quarter-frame plus another geometry pass.
MIN_SCREEN_FRACTION = 0.01


def _triangles(vertices, faces):
    points = np.asarray(vertices, dtype=float)
    indices = np.asarray(faces)
    if indices.shape[1] == 4:
        indices = indices[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    return points[indices]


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
    group = np.unique(keys, axis=0, return_inverse=True)[1].ravel()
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
    """Coplanar groups and facing are invariant for a fixed eye."""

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
        triangles = triangles[keep]
        return cls(
            triangles, normals, distances, group, triangles.mean(axis=1),
            float(np.max(np.abs(triangles), initial=0)),
        )

    def candidate(self, eye, projection):
        # Linear projection commutes with the centroid. Allow rounding in
        # both orders, then repeat the original corner test for survivors.
        centres = self.centres @ projection[:, :3].T + projection[:, 3]
        scale = self.extent * np.abs(projection[:, :3]).sum(axis=1) + np.abs(projection[:, 3])
        guard = 64 * np.finfo(float).eps * (1 + scale.max())
        x, y, z, w = centres.T
        rows = np.flatnonzero(np.maximum(np.maximum(abs(x), abs(y)), abs(z)) <= w + guard)
        if not len(rows):
            return 0, None
        visible, clip = _visible(self.triangles[rows], projection)
        rows = rows[visible]
        return _rank(clip, self.normals[rows], self.distances[rows], self.group[rows], eye)
