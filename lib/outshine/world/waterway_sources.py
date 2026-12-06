"""Resolve directed waterway axes at the source tile cores."""

import numpy as np
import shapely

from outshine.architecture.transport.route_seams import match_seams
from outshine.architecture.transport.route_tiles import geography, ordered_fragments


def waterway_features(tiles, project):
    fragments = ordered_fragments(tiles)
    seams, _ = match_seams(fragments, directed=True)
    seen = set()
    for i, fragment in enumerate(fragments):
        points = [vertex.point for vertex in fragment.vertices]
        for end in (0, -1):
            if seam := seams.get((i, end)):
                points[end] = seam[0]
        points = tuple(
            point for j, point in enumerate(points) if not j or points[j - 1] != point
        )
        key = fragment.feature, fragment.tags, points
        if len(points) < 2 or key in seen:
            continue
        seen.add(key)
        tags = dict(fragment.tags)
        if fragment.feature:
            tags.setdefault("id", fragment.feature)
        line = shapely.LineString(project(*np.asarray([geography(p) for p in points]).T))
        yield "waterway", line, tags
