"""Select one vertical mirror for a bank of coplanar windows."""

import numpy as np

from .water_reflection import ReflectionPlane

# A reference capture costs a quarter-frame plus another geometry pass.
MIN_SCREEN_FRACTION = 0.01


def pane_candidate(vertices, faces, eye, projection):
    """Rank visible panes by projected area, before occlusion by other surfaces."""
    if not len(faces):
        return 0, None
    points = np.asarray(vertices, dtype=float)
    indices = np.asarray(faces)
    if indices.shape[1] == 4:
        indices = indices[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    triangles = points[indices]
    clip = triangles @ projection[:, :3].T + projection[:, 3]
    w = clip[:, :, 3]
    centre = clip.mean(axis=1)
    visible = (w.min(axis=1) > 0) & (abs(centre[:, :3]) < centre[:, 3:]).all(axis=1)
    if not visible.any():
        return 0, None
    a, b, c = triangles[visible].transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    area = np.linalg.norm(normals, axis=1)
    facing = ((eye - a) * normals).sum(axis=1) > 0
    keep = facing & (abs(normals[:, 2]) < 1e-4 * area)
    if not keep.any():
        return 0, None
    normals = normals[keep] / area[keep, None]
    distances = ((eye - a[keep]) * normals).sum(axis=1)
    # Group in camera space to avoid offset drift in distant world coordinates.
    keys = np.rint(np.column_stack((normals[:, :2] * 1000, distances * 20)))
    _, first, group = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    ndc = clip[visible][keep, :, :2] / w[visible][keep, :, None]
    u, v = (ndc[:, 1:] - ndc[:, :1]).transpose(1, 0, 2)
    coverage = abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]) / 8
    scores = np.bincount(group.ravel(), weights=coverage)
    best = scores.argmax()
    index = first[best]
    n = normals[index]
    return scores[best], ReflectionPlane(0, n, distances[index] - n @ eye)
