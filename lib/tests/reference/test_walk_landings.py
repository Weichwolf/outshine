import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.terrain.lattice import lattice
from outshine.transport.road_bridges import BridgeGround
from outshine.transport.walk_landings import fit_walk_landing, ground_with_landing
from shapely.geometry import LineString, Polygon


class WalkLandingTest(unittest.TestCase):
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
