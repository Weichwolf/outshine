"""Mineral shoulders at natural contacts of solved at-grade pavement."""

import numpy as np

from outshine.geometry.polygons import polygonal_area
from outshine.terrain.ground_surface import shared_edges

FOREST_ROADSIDE = "forest roadside"
ROADSIDE_AGGREGATE = "forest shoulder aggregate"
PAVEMENT_MARGIN = "mineral pavement margin"
OCHRE_PAVEMENT_MARGIN = "ochre pavement margin"
OCHRE_ROADSIDE = "ochre roadside"
OCHRE_AGGREGATE = "compacted ochre aggregate"
SHOULDER_WIDTH_M = 1.45
PAVEMENT_MARGIN_M = 0.52


def roadside_contacts(road, ground, reserved):
    road = polygonal_area(road)
    if road.is_empty:
        return road
    natural = ground.difference(road.union(reserved))
    return shared_edges(road, natural, reserved.buffer(SHOULDER_WIDTH_M, quad_segs=4))


def shoulder_breaks(edges, forest, road):
    outside = forest.difference(road)
    return (
        edges.buffer(width, quad_segs=4).boundary.intersection(outside)
        for width in (0.24, 0.64, SHOULDER_WIDTH_M)
    )


def pavement_margin_breaks(edges, road):
    return (
        edges.buffer(width, quad_segs=4).boundary.intersection(road)
        for width in (0.14, 0.30, PAVEMENT_MARGIN_M)
    )


def shoulder_weights(distance, exposure):
    width = 0.72 + (SHOULDER_WIDTH_M - 0.72) * exposure
    aggregate = 0.72 + 0.26 * exposure
    return (aggregate * np.clip(1 - distance / width, 0, 1)).astype("f4")


def pavement_margin_weights(distance, exposure):
    width = 0.18 + (PAVEMENT_MARGIN_M - 0.18) * exposure
    fade = np.clip(1 - distance / width, 0, 1)
    return ((0.40 + 0.48 * exposure) * fade**2 * (3 - 2 * fade)).astype("f4")
