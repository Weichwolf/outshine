"""Shared topology for triangle soups with three private vertices per face."""

from functools import lru_cache

import numpy as np


@lru_cache(maxsize=16)
def _indices(capacity):
    # Immutable backing prevents a consumer from enabling writes on a slice.
    return np.frombuffer(np.arange(3 * capacity, dtype=np.intp).tobytes(), dtype=np.intp).reshape(-1, 3)


def sequential_faces(count):
    """Reuse power-of-two tables, retaining less than 12 MiB on 64-bit hosts."""
    if count > 1 << 18:
        return np.arange(3 * count, dtype=np.intp).reshape(-1, 3)
    capacity = 1 << max(3, (int(count) - 1).bit_length())
    return _indices(capacity)[:count]


def is_sequential(faces, vertices):
    if faces.flags.writeable or faces.dtype != np.intp or faces.shape != (len(vertices) // 3, 3):
        return False
    return faces.size == len(vertices) and np.array_equal(faces, sequential_faces(len(faces)))
