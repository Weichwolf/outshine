"""Continuous road barriers along the exposed sides of a carriageway slab."""

import numpy as np
import shapely

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .surface import _sorted_boundary

GUARD_HEIGHT_M = 0.92
MITER_LIMIT = 2.0


def _guard_faces(bases, sides):
    count, size, _ = bases.shape
    vertices = np.concatenate((bases + [0, 0, GUARD_HEIGHT_M], bases), axis=1)
    corner = np.arange(count)[:, None] * (2 * size)
    fan = np.c_[
        np.zeros(size - 2, dtype=int), np.arange(1, size - 1), np.arange(2, size)
    ]
    start = np.arange(size)
    end = (start + 1) % size
    walls = np.stack((start, start + size, end, end, start + size, end + size), axis=1)
    faces = np.concatenate(
        (
            (corner[:, None] + fan).reshape(-1, 3),
            (corner[:, None] + fan[:, ::-1] + size).reshape(-1, 3),
            (corner[:, None] + walls)[sides].reshape(-1, 3),
        )
    )
    return vertices.reshape(-1, 3), faces


def draw_road_guards(meshes, vertices, top_faces, cuts, extent, width):
    edges = _sorted_boundary(top_faces)
    axes = shapely.linestrings(vertices[edges, :2])
    nearby = np.flatnonzero(shapely.dwithin(axes, extent, width))
    pieces, owners = shapely.get_parts(
        shapely.difference(axes[nearby], cuts), return_index=True
    )
    kept = shapely.length(pieces) > CONTACT_TOLERANCE_M
    if not kept.any():
        return
    pieces = pieces[kept]
    ends = edges[nearby[owners[kept]]]
    base = vertices[ends]
    dx = base[:, 1] - base[:, 0]
    length = np.linalg.norm(dx[:, :2], axis=1)
    run = dx[:, :2] / length[:, None]
    endpoints = np.stack(
        tuple(shapely.get_coordinates(shapely.get_point(pieces, i)) for i in (0, -1)),
        axis=1,
    )
    stations = np.sort(np.einsum("nki,ni->nk", endpoints - base[:, :1, :2], run))
    bounds = np.stack((np.zeros(len(length)), length), axis=1)
    touches = np.abs(stations - bounds) <= CONTACT_TOLERANCE_M
    stations = np.where(touches, bounds, np.clip(stations, 0, length[:, None]))
    inner = base[:, :1] + dx[:, None] * (stations / length[:, None])[:, :, None]
    inner[touches] = base[touches]
    reach = stations[:, 1] - stations[:, 0]
    offset = width * run[:, ::-1] * [1, -1]
    outer = inner.copy()
    outer[:, :, :2] += offset[:, None]
    sides = np.ones((len(ends), 4), dtype=bool)
    starts = {ends[i, 0]: i for i in np.flatnonzero(touches[:, 0])}
    bevels = []
    for i in np.flatnonzero(touches[:, 1]):
        if (j := starts.get(ends[i, 1])) is None:
            continue
        alignment = float(run[i] @ run[j])
        if alignment <= -1 + 1e-8:
            continue
        miter = (offset[i] + offset[j]) / (1 + alignment)
        turn = run[i, 0] * run[j, 1] - run[i, 1] * run[j, 0]
        if (
            np.linalg.norm(miter) <= MITER_LIMIT * width
            and miter @ run[i] > -reach[i] / 2
            and miter @ run[j] < reach[j] / 2
        ):
            outer[i, 1, :2] = outer[j, 0, :2] = inner[i, 1, :2] + miter
        elif turn > 0:
            bevels.append((inner[i, 1], outer[i, 1], outer[j, 0]))
        else:
            continue
        sides[i, 2] = sides[j, 0] = False
    strips = np.stack((inner[:, 0], outer[:, 0], outer[:, 1], inner[:, 1]), axis=1)
    meshes.add("bridge deck", *_guard_faces(strips, sides))
    if bevels:
        sides = np.broadcast_to([False, True, False], (len(bevels), 3))
        meshes.add("bridge deck", *_guard_faces(np.asarray(bevels), sides))
