"""Suitability for thin colonization on exposed stone beside solved water."""

import numpy as np
import shapely

from outshine.water.shore_grade import smoothstep

STONE_COVER = "stone moss and lichen"
SHORE_STONE_SUSCEPTIBILITY = {
    "retaining wall": 1.0,
    "bridge limestone": 0.75,
    "arch sandstone": 0.85,
}
SHORE_STONE_SURFACES = {
    name: f"{name} with shore colonization" for name in SHORE_STONE_SUSCEPTIBILITY
}
SHORE_STONE_BASES = {mixed: base for base, mixed in SHORE_STONE_SURFACES.items()}


def shore_stone_weights(shore, source, vertices, susceptibility):
    """Use persistent water contact and elevation above it as habitat proxies."""
    index, owners = shore.coast_segments
    vertices = np.asarray(vertices)
    weights = np.zeros(len(vertices), dtype="f4")
    xy = vertices[:, :2]
    matches, distance = index.query_nearest(
        shapely.points(xy), max_distance=8.0, return_distance=True
    )
    hits, edges = matches
    bodies = owners[edges]
    for number in np.unique(bodies):
        use = bodies == number
        rows = hits[use]
        rise = vertices[rows, 2] - shore.bodies[number].heights(source, xy[rows])
        dry = smoothstep(np.clip((rise + 0.08) / 0.09, 0, 1))
        low = 1 - smoothstep(np.clip((rise - 0.40) / 2.6, 0, 1))
        near = 1 - smoothstep(np.clip((distance[use] - 0.75) / 7.25, 0, 1))
        np.maximum.at(weights, rows, susceptibility * dry * low * near)
    return weights
