"""Decode large MVT polygon groups without allocating a Python object per corner."""

from dataclasses import dataclass

import numpy as np
import shapely


@dataclass(frozen=True, slots=True)
class TileRings:
    xy: np.ndarray
    rings: np.ndarray
    polygons: np.ndarray

    def shape(self, *, project=None):
        offsets = self.rings, self.polygons, np.array([0, len(self.polygons) - 1])
        xy = self.xy if project is None else project(self.xy.astype(float))
        return shapely.from_ragged_array(shapely.GeometryType.MULTIPOLYGON, xy, offsets)[0]

    def coordinates(self):
        """Use the ordinary nested representation for JSON cache identities."""
        points = self.xy.tolist()
        rings = [points[a:b] for a, b in zip(self.rings[:-1], self.rings[1:], strict=True)]
        return [rings[a:b] for a, b in zip(self.polygons[:-1], self.polygons[1:], strict=True)]


def tile_rings(commands):
    """Batch MoveTo(1), LineTo(n), ClosePath(1) rings with a shared delta cursor."""
    if not 1024 <= len(commands) <= 1_000_000:
        return None
    words = np.fromiter(commands, dtype=np.int64, count=len(commands))
    moves = []
    i = 0
    while i < len(words):
        if i + 4 >= len(words) or words[i] != 9:
            return None
        line = int(words[i + 3])
        if line < 18 or line & 7 != 2:
            return None
        moves.append(i)
        i += 5 + 2 * (line >> 3)
        if i > len(words) or words[i - 1] != 15:
            return None
    if len(moves) < 2:
        return None
    moves = np.asarray(moves)
    arguments = np.ones(len(words), dtype=bool)
    # Only MoveTo, LineTo and ClosePath are not coordinate deltas.
    close = np.r_[moves[1:], len(words)] - 1
    arguments[moves] = arguments[moves + 3] = arguments[close] = False
    delta = words[arguments].reshape(-1, 2)
    xy = ((delta >> 1) ^ -(delta & 1)).cumsum(axis=0)
    # Bound the sum of products in int64. Unusual rings use the scalar decoder.
    if np.max(abs(xy)) > 1_000_000:
        return None
    # Each preceding ring contributes three command words.
    starts = (moves - 3 * np.arange(len(moves))) // 2
    ends = np.r_[starts[1:], len(xy)] - 1
    if np.any(np.all(xy[ends] == xy[starts], axis=1)):
        return None
    # Close each ring without resetting the MVT cursor.
    rings = np.r_[starts, len(xy)] + np.arange(len(starts) + 1)
    slots = np.arange(rings[-1]) - np.repeat(np.arange(len(starts)), np.diff(rings))
    slots[rings[1:] - 1] = starts
    closed = xy[slots]
    x, y = closed.T
    cross = x[:-1] * y[1:] - y[:-1] * x[1:]
    cross[rings[1:-1] - 1] = 0
    area = np.add.reduceat(cross, rings[:-1])
    if np.any(area == 0):
        return None
    shells = np.flatnonzero((area > 0) == (area[0] > 0))
    if len(shells) < 2:
        return None
    return TileRings(closed, rings, np.r_[shells, len(area)])
