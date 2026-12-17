"""Static overflow on a continuous triangulated floor with explicit exits."""

from dataclasses import dataclass
from heapq import heapify, heappop, heappush

import numpy as np


@dataclass(frozen=True, slots=True)
class FloorDrainage:
    depth: np.ndarray
    receivers: np.ndarray
    sinks: tuple[tuple[int, ...], ...]


def floor_drainage(vertices, faces, outlets):
    """Find maximum standing depths at vertices and all closed local minima.

    Edges on the boundary are impermeable unless marked as outlets. At any
    water level, a nonempty triangle sublevel set contains a vertex and is
    convex. Two such sets meeting on an edge share its lower endpoint. Thus
    flooding the edges gives exact spill levels on a conforming linear mesh.
    """
    z = np.asarray(vertices)[:, 2]
    if not np.isfinite(z).all():
        raise ValueError("finite floor heights required")
    neighbours = [set() for _ in z]
    for a, b, c in faces:
        neighbours[a].update((b, c))
        neighbours[b].update((a, c))
        neighbours[c].update((a, b))

    spill = np.full(len(z), np.inf)
    pending = [(z[i], i) for i in outlets]
    receivers = np.full(len(z), -1, dtype=int)
    for _, i in pending:
        receivers[i] = i
    heapify(pending)
    for height, i in pending:
        spill[i] = height
    while pending:
        level, i = heappop(pending)
        for j in neighbours[i]:
            if np.isinf(spill[j]):
                # The lowest accessible neighbour reaches this vertex first.
                receivers[j] = i
                spill[j] = max(level, z[j])
                heappush(pending, (spill[j], j))

    # A flat can cross many triangles. Only a whole component with no
    # descending edge needs an inlet, even when most vertices look trapped.
    sinks = []
    seen = spill == z
    for i in range(len(z)):
        if seen[i]:
            continue
        seen[i] = True
        flat = [i]
        closed = True
        for v in flat:
            for j in neighbours[v]:
                if z[j] < z[i]:
                    closed = False
                elif z[j] == z[i] and not seen[j]:
                    seen[j] = True
                    flat.append(int(j))
        if closed:
            sinks.append(tuple(sorted(flat)))
    return FloorDrainage(spill - z, receivers, tuple(sinks))
