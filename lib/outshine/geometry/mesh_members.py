"""Closed rectangular members shared by stairs and bridge structures."""

import numpy as np


def rectangular_member(
    meshes, start, end, transverse, width, thickness, material, *, end_section=None
):
    axis = end - start
    length = np.linalg.norm(axis)
    if length < 1e-6:
        return
    axis /= length
    right = transverse - (transverse @ axis) * axis
    right /= np.linalg.norm(right)
    up = np.cross(axis, right)
    basis = np.stack((right, up))
    corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) / 2
    start_ring = (corners * [width, thickness]) @ basis
    end_ring = start_ring if end_section is None else (corners * end_section) @ basis
    faces = [
        (0, 2, 1),
        (0, 3, 2),
        (4, 5, 6),
        (4, 6, 7),
        (0, 1, 5),
        (0, 5, 4),
        (1, 2, 6),
        (1, 6, 5),
        (2, 3, 7),
        (2, 7, 6),
        (3, 0, 4),
        (3, 4, 7),
    ]
    meshes.add(material, np.vstack((start + start_ring, end + end_ring)), faces)


def circular_sweep(meshes, centers, lateral, radius, material, sides=8):
    tangent = np.gradient(centers, axis=0)
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    lateral = np.broadcast_to(lateral, tangent.shape)
    vertical = np.cross(tangent, lateral)
    angle = np.arange(sides) * (2 * np.pi / sides)
    radial = (
        np.cos(angle)[None, :, None] * lateral[:, None, :]
        + np.sin(angle)[None, :, None] * vertical[:, None, :]
    )
    vertices = centers[:, None, :] + radial * radius
    ring = np.arange(sides)
    lower = np.arange(len(centers) - 1)[:, None] * sides
    a, b = lower + ring, lower + (ring + 1) % sides
    faces = np.stack((a, b, a + sides, b, b + sides, a + sides), axis=-1)
    meshes.add(material, vertices.reshape(-1, 3), faces.reshape(-1, 3))
