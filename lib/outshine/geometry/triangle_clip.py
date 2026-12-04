"""Clip indexed triangles to the positive side of a scalar field."""

import numpy as np


def clip_triangles(vertices, faces, distance):
    """Interpolate all vertex attributes and keep the input winding."""
    count = (distance[faces] >= 0).sum(axis=1)
    clipped = [faces[count == 3]]
    points = [vertices]
    offset = len(vertices)
    for kept in (1, 2):
        mixed = faces[count == kept]
        if not len(mixed):
            continue
        lone = (distance[mixed] >= 0) == (kept == 1)
        order = (np.argmax(lone, axis=1)[:, None] + np.arange(3)) % 3
        a, b, c = np.take_along_axis(mixed, order, axis=1).T
        intersections = []
        for end in (b, c):
            fraction = distance[a] / (distance[a] - distance[end])
            points.append(vertices[a] + fraction[:, None] * (vertices[end] - vertices[a]))
            intersections.append(np.arange(offset, offset + len(end)))
            offset += len(end)
        ab, ac = intersections
        if kept == 1:
            clipped.append(np.column_stack((a, ab, ac)))
        else:
            clipped.extend((np.column_stack((ab, b, c)), np.column_stack((ab, c, ac))))
    return np.concatenate(points), np.concatenate(clipped)
