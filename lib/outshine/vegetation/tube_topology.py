"""Shared closed ring topology and hard cap corner normals for swept branch surfaces."""

import numpy as np


class InvalidTubeSurface(ValueError):
    """A swept surface produced degenerate or inconsistently oriented faces."""


def ring_faces(ring, cap):
    """Join ordered rings and close both ends with consecutive cap vertices."""
    sides = ring.shape[1]
    a, b = ring[:-1], np.roll(ring[:-1], -1, axis=1)
    d, c = ring[1:], np.roll(ring[1:], -1, axis=1)
    faces = np.stack(
        (np.stack((a, d, c), axis=-1), np.stack((a, c, b), axis=-1)), axis=2
    ).reshape(-1, 3)
    base = np.column_stack(
        (np.full(sides, cap), ring[0], np.roll(ring[0], -1))
    )
    tip = np.column_stack(
        (np.full(sides, cap + 1), np.roll(ring[-1], -1), ring[-1])
    )
    return np.vstack((faces, base, tip)).astype(np.int32)


def close_rings(surface, normals, centre, tangents):
    """Close one tube or a batch with the same rings and shared face indices."""
    *batch, stations, sides, _ = surface.shape
    size = stations * sides
    vertices = np.concatenate(
        (surface.reshape(*batch, size, 3), centre[..., :1, :], centre[..., -1:, :]), axis=-2,
    )
    normals = np.concatenate(
        (normals.reshape(*batch, size, 3), -tangents[..., :1, :], tangents[..., -1:, :]), axis=-2,
    )
    faces = ring_faces(np.arange(size).reshape(-1, sides), size)
    corners = normals[..., faces, :]
    corners[..., -2 * sides : -sides, :, :] = -tangents[..., 0, None, None, :]
    corners[..., -sides:, :, :] = tangents[..., -1, None, None, :]
    points = vertices[..., faces, :]
    cross = np.cross(
        points[..., 1, :] - points[..., 0, :], points[..., 2, :] - points[..., 0, :],
    )
    if (
        not np.isfinite(vertices).all()
        or not np.isfinite(corners).all()
        or not np.all(np.sum(cross[..., None, :] * corners, axis=-1) > 0)
    ):
        raise InvalidTubeSurface(
            "tube subdivision does not resolve the oriented surface"
        )
    return {"vertices": vertices, "faces": faces, "normals": corners.reshape(*batch, -1, 3)}
