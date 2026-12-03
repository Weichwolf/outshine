"""Emit the exposed finish between fitted shores and water levels."""

import numpy as np

from outshine.geometry.mesh_buffers import boundary_edges, vertical_faces

WALL_WATERLINE_STATIONS_M = (0.0, 0.045, 0.10, 0.18, 0.27, 0.39, 0.54, 0.72, 0.95, 1.3, 2.0)


def retaining_faces(meshes, tops, levels):
    """Sample the fitted vertical face near its own waterline without moving it."""
    for top, level in zip(tops, levels, strict=True):
        length = np.linalg.norm(top[1, :2] - top[0, :2])
        if length <= 1e-7:
            continue
        columns = np.linspace(0.0, 1.0, int(np.ceil(length / 0.55)) + 1)
        crest = top[0] + columns[:, None] * (top[1] - top[0])
        bottom = level[0] + columns * (level[1] - level[0])
        rows = np.minimum(bottom[:, None] + WALL_WATERLINE_STATIONS_M, crest[:, 2:3])
        z = np.column_stack((rows, crest[:, 2]))
        points = np.concatenate(
            (np.broadcast_to(crest[:, None, :2], (*z.shape, 2)), z[..., None]), axis=2,
        )
        indices = np.arange(z.size).reshape(z.shape)
        a, b = indices[:-1, :-1], indices[1:, :-1]
        panels = np.stack((a + 1, a, b + 1, b + 1, a, b), axis=-1).reshape(-1, 3)
        unique, inverse = np.unique(points.reshape(-1, 3), axis=0, return_inverse=True)
        panels = inverse[panels]
        valid = np.all(np.diff(np.sort(panels, axis=1), axis=1) != 0, axis=1)
        if valid.any():
            meshes.add("retaining wall", unique, panels[valid])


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
        retaining_faces(meshes, top[retained], level[retained])


def clip_wall_to_water(top, level):
    rise = top[:, :, 2] - level
    rows, bank = np.nonzero(rise < 0)
    other = 1 - bank
    fraction = -rise[rows, bank] / (rise[rows, other] - rise[rows, bank])
    top[rows, bank] += fraction[:, None] * (top[rows, other] - top[rows, bank])
    level[rows, bank] = top[rows, bank, 2]
    return top, level
