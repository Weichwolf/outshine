"""Indexed radial rays and raised centres for open flower heads."""

import numpy as np


def radial_rays(count, inner, outer, width, rise, phase, *, detailed=True):
    angle = phase + np.arange(count) * (2 * np.pi / count)
    along = np.column_stack((np.cos(angle), np.sin(angle)))
    across = np.column_stack((-along[:, 1], along[:, 0]))
    t = np.array((0.0, 0.26, 0.72, 1.0)) if detailed else np.array((0.0, 0.26, 1.0))
    radial = inner + (outer - inner) * t
    half_width = width / 2 * np.interp(t, (0, 0.26, 0.72, 1), (0.40, 0.83, 1, 0.23))
    centre = along[:, None, :] * radial[None, :, None]
    offset = across[:, None, :] * half_width[None, :, None]
    xy = np.stack((centre - offset, centre + offset), axis=2)
    z = np.broadcast_to(rise * t[None, :, None, None] ** 1.65, (*xy.shape[:-1], 1))
    vertices = np.concatenate((xy, z), axis=-1).reshape(-1, 3)
    starts = np.arange(count)[:, None] * (2 * len(t)) + 2 * np.arange(len(t) - 1)
    faces = starts[..., None] + np.array((0, 2, 3, 0, 3, 1))
    return vertices, faces.reshape(count, -1, 3)


def flower_disc(radius, height, phase, sides=16):
    angle = phase + np.arange(sides) * (2 * np.pi / sides)
    xy = np.column_stack((np.cos(angle), np.sin(angle)))
    lower = np.column_stack((radius * xy, np.zeros(sides)))
    upper = np.column_stack((0.64 * radius * xy, np.full(sides, 0.86 * height)))
    index = np.arange(sides)
    following = np.roll(index, -1)
    triangles = np.column_stack((
        index, following, index + sides,
        following, following + sides, index + sides,
        index + sides, following + sides, np.full(sides, 2 * sides),
    ))
    return np.vstack((lower, upper, [0, 0, height])), triangles.reshape(-1, 3)
