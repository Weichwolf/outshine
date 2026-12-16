"""Share top vertices across equally oriented extrusion faces."""

import numpy as np


def top_mapping(points, indices, target, normal, known):
    mapping = {}
    for index, point in zip(indices, target, strict=True):
        matches = known.setdefault(index, [])
        found = next(
            (
                value
                for direction, value in matches
                if np.allclose(normal, direction, rtol=0.0, atol=1e-10)
            ),
            None,
        )
        if found is None:
            found = len(points)
            points.append(point.tolist())
            matches.append((normal, found))
        mapping[index] = found
    return mapping
