"""Directional contacts on an explicitly selected triangle support."""

import numpy as np


class TriangleContacts:
    """Cast batches of unit rays at a local, consistently wound support mesh."""

    def __init__(self, triangles):
        self.origin, second, third = np.asarray(triangles, dtype=float).transpose(1, 0, 2)
        self.edge_a = second - self.origin
        self.edge_b = third - self.origin
        normal = np.cross(self.edge_a, self.edge_b)
        area = np.linalg.norm(normal, axis=1, keepdims=True)
        self.normals = normal / np.maximum(area, 1e-15)

    def first_hits(self, origins, directions, *, reach):
        """Return ray rows, face indices, positions and barycentric weights."""
        if not len(self.origin):
            return (
                np.empty(0, dtype=int), np.empty(0, dtype=int),
                np.empty((0, 3)), np.empty((0, 3)),
            )
        origins = np.asarray(origins, dtype=float)
        directions = np.broadcast_to(directions, origins.shape)
        cross = np.cross(directions[:, None, :], self.edge_b[None, :, :])
        det = np.einsum("nfi,fi->nf", cross, self.edge_a)
        facing = det > 1e-12
        inverse = np.divide(1.0, det, out=np.zeros_like(det), where=facing)
        delta = origins[:, None, :] - self.origin
        u = np.sum(delta * cross, axis=2) * inverse
        cross = np.cross(delta, self.edge_a)
        v = np.einsum("nfi,ni->nf", cross, directions) * inverse
        distance = np.einsum("nfi,fi->nf", cross, self.edge_b) * inverse
        eligible = facing & (u >= -1e-10) & (v >= -1e-10) & (u + v <= 1 + 1e-10)
        eligible &= (distance >= 0) & (distance <= reach)
        distance[~eligible] = np.inf
        face = distance.argmin(axis=1)
        rows = np.flatnonzero(np.isfinite(distance[np.arange(len(origins)), face]))
        face = face[rows]
        travelled = distance[rows, face]
        positions = origins[rows] + travelled[:, None] * directions[rows]
        u, v = u[rows, face], v[rows, face]
        return rows, face, positions, np.column_stack((1 - u - v, u, v))
