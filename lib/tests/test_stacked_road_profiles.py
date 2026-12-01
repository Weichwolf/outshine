import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.road_bridge_networks import (
    face_height,
    surface_overlay,
)
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.stacked_road_profiles import (
    RoadOpening,
    RoadSurface,
    fit_stacked_road_profiles,
)
from outshine.architecture.transport.viaducts import SLAB_DEPTH
from outshine.terrain.lattice import lattice


class StackedRoadProfilesTest(unittest.TestCase):
    def test_levels_share_clearance_without_changing_road_ties(self):
        def height(xy):
            return np.zeros(len(xy))

        source = SimpleNamespace(height=height)
        grid = np.arange(-100.0, 101.0, 5.0)
        ground = BridgeGround(source, *lattice(grid, grid, height))
        upper = RoadSurface(
            patch_mesh(
                shapely.box(-90, -3, 90, 3), lambda xy: height(xy) + 3, np.zeros(2), 5
            ),
            (shapely.LineString([(-90, 0), (90, 0)]),),
            tuple(shapely.LineString([(x, -3), (x, 3)]) for x in (-90, 90)),
            np.array([0.005]),
            0.0,
        )
        lower = RoadSurface(
            patch_mesh(shapely.box(-3, -90, 3, 90), height, np.zeros(2), 5),
            (shapely.LineString([(0, -90), (0, 90)]),),
            tuple(shapely.LineString([(-3, y), (3, y)]) for y in (-90, 90)),
            np.array([0.12]),
            4.0,
        )
        opening = RoadOpening(0, 1, shapely.box(-3, -3, 3, 3), 4.95 + SLAB_DEPTH)
        fitted = fit_stacked_road_profiles((upper, lower), (opening,), ground, source)
        self.assertIsNotNone(fitted)
        high, low = fitted
        points, a, b = surface_overlay(high, low, opening.footprint)
        gap = face_height(high, a, points) - face_height(low, b, points) - SLAB_DEPTH
        self.assertGreaterEqual(gap.min(), 4.95 - 2e-6)
        for road, mesh in zip((upper, lower), fitted, strict=True):
            ties = shapely.dwithin(
                shapely.points(mesh.vertices[:, :2]),
                shapely.union_all(road.anchors),
                2e-6,
            )
            np.testing.assert_allclose(
                mesh.vertices[ties, 2],
                road.pavement.vertices[ties, 2],
                atol=2e-6,
                rtol=0,
            )
        self.assertIsNone(
            fit_stacked_road_profiles(
                (upper, replace(lower, ground_relief_m=0.0)), (opening,), ground, source
            )
        )
        partial = replace(opening, footprint=shapely.box(-3, -3, 3, 4))
        self.assertIsNone(
            fit_stacked_road_profiles((upper, lower), (partial,), ground, source)
        )
