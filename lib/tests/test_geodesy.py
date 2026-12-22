"""WGS84 reference points and consistent projection across sample layouts."""

import unittest

import numpy as np
from outshine.geometry.geodesy import ecef


class EarthCoordinates(unittest.TestCase):
    def test_equator_antimeridian_and_poles(self):
        points = ecef([0., 0., 90., -90.], [0., 180., 45., -30.], [5., 0., 0., 0.])
        np.testing.assert_allclose(points, [
            [6378142., 0., 0.], [-6378137., 0., 0.],
            [0., 0., 6356752.31424518], [0., 0., -6356752.31424518],
        ], atol=1e-8, rtol=0)

    def test_long_strided_stream_matches_grid_with_broadcast_height(self):
        for dtype in (np.float32, np.float64):
            coordinates = np.linspace([-90., 180.], [90., -180.], 32769, dtype=dtype)
            lat, lon = coordinates[::-1].T
            height = dtype(-12.5)
            grid = ecef(lat.reshape(3, -1), lon.reshape(3, -1), height)
            points = ecef(lat, lon, height)
            np.testing.assert_array_equal(points, grid.reshape(-1, 3), strict=True)
            coordinates[0, 1] = 181.
            with self.assertRaises(ValueError):
                ecef(lat, lon, height)
