"""Subtract convex volumes from polygons with interpolated vertex channels."""

import numpy as np


def _split(polygon, distances):
    inside, outside = [], []
    previous, before = polygon[-1], distances[-1]
    for current, after in zip(polygon, distances, strict=True):
        if before * after < 0:
            start, stop, first, last = (
                (previous, current, before, after)
                if before < after
                else (current, previous, after, before)
            )
            crossing = start - first / (last - first) * (stop - start)
            inside.append(crossing)
            outside.append(crossing)
        if after >= 0:
            inside.append(current)
        if after <= 0:
            outside.append(current)
        previous, before = current, after
    return np.asarray(inside), np.asarray(outside)


def outside_convex(polygon, normals, offsets):
    """Keep pieces outside the intersection of the nonnegative half-spaces."""
    inside = polygon
    outside = []
    for normal, offset in zip(normals, offsets, strict=True):
        distances = inside[:, :3] @ normal + offset
        if distances.min() >= 0:
            continue
        if distances.max() <= 0:
            return (polygon,)
        inside, remainder = _split(inside, distances)
        if len(remainder) >= 3:
            outside.append(remainder)
        if len(inside) < 3:
            return (polygon,)
    return outside
