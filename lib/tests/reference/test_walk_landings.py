import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.stair_landings import fit_landing
from outshine.architecture.transport.stairs import StairPort
from outshine.architecture.transport.walk_landings import (
    fit_walk_landing,
    ground_with_landing,
)
from outshine.terrain.lattice import lattice
from shapely.geometry import LineString, Point, Polygon, box


class WalkLandingTest(unittest.TestCase):
    def test_stair_landing_meets_shared_walkway_at_its_existing_height(self):
        port = StairPort((0, 0), np.array([[0, 1], [0, -1]]), 0.5)
        pieces, _, _ = fit_landing(
            np.array([[0.0, 0.0], [6.0, 0.0]]),
            (port, None),
            2.0,
            lambda points: np.zeros(len(points)),
            box(-2, -2, 8, 2),
            Polygon(),
            Polygon(),
            "sidewalk",
            (),
            shared_walk=box(4.5, -0.8, 7, 0.8),
        )

        def height(x):
            point = Point(x, 0.0)
            piece = next(p for p in pieces if p.footprint.covers(point))
            return piece.heights(np.array([[x, 0.0, 0.0]]))[0]

        self.assertAlmostEqual(height(0), port.elevation)
        self.assertGreater(height(2), 0)
        self.assertAlmostEqual(height(4.75), 0)

    def test_levels_shared_path_and_stitches_back_to_original_slope(self):
        def elevation(xy):
            return xy[:, 0] * 0.04 + xy[:, 1] * 0.13

        grid = np.arange(-20.0, 22, 2)
        z = grid[None, :] * 0.04 + grid[:, None] * 0.13
        ground = BridgeGround(
            SimpleNamespace(height=elevation), *lattice(grid, grid, z)
        )
        axis = LineString([(0, 0), (12.5, 0)])
        tie = LineString([(7.5, -0.9), (7.5, 0.9)])
        apron = fit_walk_landing(ground, axis, tie, 0.08, Polygon(), (), ())
        self.assertIsNotNone(apron)
        surface = ground_with_landing(ground, apron, apron.footprint)

        pairs = np.stack(
            (
                np.c_[np.linspace(7.5, 12.5, 26), np.full(26, -0.85)],
                np.c_[np.linspace(7.5, 12.5, 26), np.full(26, 0.85)],
            )
        )
        z_left, z_right = surface.height(pairs.reshape(-1, 2)).reshape(2, -1)
        self.assertLessEqual(abs(z_left - z_right).max() / 1.7, 0.020002)
        np.testing.assert_allclose(z_left[0], z_right[0], atol=2e-6)
        boundary = shapely.get_coordinates(
            shapely.segmentize(apron.footprint.boundary, 0.13)
        )
        np.testing.assert_allclose(
            surface.height(boundary), elevation(boundary), atol=2e-6
        )

        driveway = (LineString([(10.5, -10), (10.5, 10)]), {"class": "service"})
        self.assertIsNone(
            fit_walk_landing(ground, axis, tie, 0.08, Polygon(), (), (driveway,))
        )
