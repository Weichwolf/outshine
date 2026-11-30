"""Natural forest shoulder materials next to solved at-grade pavement."""

import numpy as np

from outshine.terrain.ground_surface import shared_edges

FOREST_ROADSIDE = "forest roadside"
ROADSIDE_AGGREGATE = "forest shoulder aggregate"
SHOULDER_WIDTH_M = 1.45


def forest_road_contacts(road, forest, reserved):
    natural = forest.difference(road.union(reserved))
    return shared_edges(road, natural, reserved.buffer(SHOULDER_WIDTH_M, quad_segs=4))


def shoulder_breaks(edges, forest, road):
    outside = forest.difference(road)
    return (
        edges.buffer(width, quad_segs=4).boundary.intersection(outside)
        for width in (0.24, 0.64, SHOULDER_WIDTH_M)
    )


def shoulder_weights(distance, exposure):
    width = 0.72 + (SHOULDER_WIDTH_M - 0.72) * exposure
    aggregate = 0.72 + 0.26 * exposure
    return (aggregate * np.clip(1 - distance / width, 0, 1)).astype("f4")
