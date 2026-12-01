"""Emit the exposed finish between fitted shores and water levels."""

import numpy as np

from outshine.geometry.mesh_buffers import boundary_edges, vertical_faces


def retained_wall_edges(body, source, edges):
    if body.control is None or body.control.retaining_limits_m is None:
        return np.zeros(len(edges), dtype=bool)
    strength, _ = body.control.retaining_profile(source, edges[:, :, :2].mean(axis=1))
    return strength > 0.02


def dry_shore_edges(shore, vertices, faces):
    triangles = vertices[faces]
    a, b, c = triangles[:, :, :2].transpose(1, 0, 2)
    u, v = b - a, c - a
    up = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0] > 1e-12
    sides = triangles[up][:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2, 3)
    return shore.shoreline_edges(sides)


def shore_walls(meshes, material, source, shore, banks=None, *, dry_banks=None):
    banks = shore.shoreline_edges(banks) if dry_banks is None else dry_banks
    if not len(banks):
        return
    for body, contact in zip(shore.bodies, shore.contacts, strict=True):
        top = boundary_edges(banks, contact)
        if not len(top):
            continue
        if dry_banks is None:
            top = shore.deform(source, top[:, ::-1].reshape(-1, 3)).reshape(-1, 2, 3)
        level = body.heights(source, top[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
        exposed = (top[:, :, 2] > level + 0.005).any(axis=1)
        top, level = top[exposed], level[exposed] - 0.005
        retained = retained_wall_edges(body, source, top) | shore.revetment_edges(top)
        top, level = clip_wall_to_water(top, level)
        vertical_faces(meshes, material, top[~retained], level[~retained])
        vertical_faces(meshes, "retaining wall", top[retained], level[retained])


def clip_wall_to_water(top, level):
    rise = top[:, :, 2] - level
    rows, bank = np.nonzero(rise < 0)
    other = 1 - bank
    fraction = -rise[rows, bank] / (rise[rows, other] - rise[rows, bank])
    top[rows, bank] += fraction[:, None] * (top[rows, other] - top[rows, bank])
    level[rows, bank] = top[rows, bank, 2]
    return top, level
