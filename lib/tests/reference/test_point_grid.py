"""Compare shared polygon decisions with per-point GEOS predicates."""

import unittest

import numpy as np
import shapely
from outshine.geometry.point_grid import PointGrid, PolygonGrid, rectangle_coverage


class PointGridTest(unittest.TestCase):
    def test_external_boxes_do_not_spend_the_budget_on_edge_points(self):
        xy = np.repeat([[0., 0.], [2., 2.]], 1024, axis=0)
        grid = PointGrid(xy)
        ends = np.tile([[-1., 0.], [0., -1.], [3., 2.], [2., 3.]], (256, 1))
        rows, hits = grid.pairs(ends, ends)
        self.assertEqual((rows.size, hits.size), (0, 0))
        # Retain original row numbers and inclusive contacts on both sides.
        lower = ends.copy()
        upper = ends.copy()
        upper[100] = 0
        lower[902] = 2
        rows, hits = grid.pairs(lower, upper)
        np.testing.assert_array_equal(rows, np.repeat([100, 902], 1024))
        np.testing.assert_array_equal(hits, np.arange(len(xy)))
        self.assertIsNone(grid.pairs(np.zeros_like(ends), np.zeros_like(ends)))

    def test_sparse_samples_in_a_dense_panel_grid(self):
        xy = np.array([[0., 0.], [0., 1.], [1., 1.], [.5, .5], [.5, .5]])
        grid = PointGrid(xy, target_cells=65536)
        self.assertEqual(grid.side, 256)
        low = np.array([[0., .5], [.5, .5], [1., 1.]])
        high = np.array([[.5, 1.], [.5, .5], [2., 2.]])
        rows, hits = grid.pairs(low, high)
        expected = np.all((xy >= low[:, None]) & (xy <= high[:, None]), axis=2)
        np.testing.assert_array_equal(np.sort(rows * len(xy) + hits), np.flatnonzero(expected))
        self.assertEqual(PointGrid(xy[:0], target_cells=65536).side, 0)

    def test_large_grid_keeps_input_order_in_repeated_cells_and_empty_columns(self):
        xy = np.random.default_rng(3).integers(-20, 21, size=(65537, 2)).astype(float)
        grid = PointGrid(xy[::-1])
        i, j = grid.cell(xy[::-1])
        keys = i * grid.side + j
        np.testing.assert_array_equal(grid.order, keys.argsort(kind="stable"))
        np.testing.assert_array_equal(np.diff(grid.offsets), np.bincount(keys, minlength=grid.side**2))
        rows, hits = grid.pairs(np.array([[-20., -20.]]), np.array([[20., 20.]]))
        np.testing.assert_array_equal(rows, 0)
        np.testing.assert_array_equal(hits, grid.order)

    def test_strided_points_keep_cell_order_and_exact_window_contacts(self):
        xyz = np.zeros((4096, 3))
        xyz[:, 0] = np.arange(len(xyz)) % 65 - 32
        for xy in (xyz[::-1, :2], xyz[:, 1::-1].astype(np.float32)):
            grid = PointGrid(xy)
            cells = np.clip((xy - xy.min(axis=0)) * grid.scale, 0, grid.side - 1).astype(int)
            keys = cells[:, 0] * grid.side + cells[:, 1]
            np.testing.assert_array_equal(grid.order, np.argsort(keys, kind="stable"))
            samples = xy[:65]
            rows, hits = grid.pairs(samples, samples)
            np.testing.assert_array_equal(xy[hits], samples[rows])
            np.testing.assert_array_equal(np.sort(hits), np.arange(len(xy)))


class PolygonGridTest(unittest.TestCase):
    def test_holes_islands_and_exact_boundaries(self):
        outer = shapely.box(0, 0, 512, 512)
        hole = shapely.box(64, 64, 448, 448)
        island = shapely.Polygon([(128, 128), (384, 128), (256, 384)])
        area = shapely.segmentize(shapely.MultiPolygon([outer.difference(hole), island]), 8)
        grid = PolygonGrid(area)
        corners = shapely.get_coordinates(area)
        xy = np.vstack((
            corners, np.nextafter(corners, np.inf), np.nextafter(corners, -np.inf),
            [[0, 0], [512, 512], [64, 66], [447, 448], [192, 256], [1e10, 200], [256, -1e10]],
            np.random.default_rng(73).uniform(-80, 600, (65537, 2)),
        ))
        for strict, predicate in ((True, shapely.contains_xy), (False, shapely.intersects_xy)):
            for points in (xy, xy[::-1], xy.astype(np.float32)):
                np.testing.assert_array_equal(grid.test(points, strict=strict), predicate(area, *points.T))
        self.assertTrue(np.any(grid.table == 1))
        self.assertTrue(np.any(grid.table == -1))

    def test_thin_diagonal_and_long_unsegmented_edges(self):
        coast = shapely.LineString([(-10, 4), (15, -20), (0, 50)]).buffer(.0001, quad_segs=64)
        x = np.linspace(-10, 15, 40000)
        y = 4 - (x + 10) * 24 / 25
        points = np.vstack((np.column_stack((x, y)), np.column_stack((x, y + .001))))
        grid = PolygonGrid(coast)
        np.testing.assert_array_equal(grid.test(points), shapely.intersects_xy(coast, *points.T))
        # The two long diagonal segments span most of the bounding box.
        # Exact queries should only be necessary in narrow bands along them.
        self.assertLess(np.count_nonzero(grid.table == 0), grid.table.size // 10)

    def test_small_batches_collections_and_nonfinite_samples_use_exact_predicate(self):
        ring = shapely.segmentize(shapely.box(-10, -10, 10, 10), .5)
        points = np.zeros((65536, 2))
        for area in (shapely.Polygon(), shapely.GeometryCollection([ring]), shapely.Point(0, 0)):
            grid = PolygonGrid(area)
            np.testing.assert_array_equal(grid.test(points), shapely.intersects_xy(area, *points.T))
            self.assertIsNone(grid.table)
        grid = PolygonGrid(ring)
        points[0] = np.nan
        for xy in (points, points[1:4]):
            np.testing.assert_array_equal(grid.test(xy), shapely.intersects_xy(ring, *xy.T))
            self.assertIsNone(grid.table)

    def test_rectangle_marking_respects_empty_clipped_and_overlapping_ranges(self):
        lower = np.array([(0, 0), (1, 2), (4, 4), (2, 3), (0, 0)])
        upper = np.array([(3, 3), (4, 5), (4, 5), (3, 3), (3, 3)])
        expected = np.zeros((4, 5), dtype=bool)
        for (x, y), (u, v) in zip(lower, upper, strict=True):
            expected[x:u, y:v] = True
        np.testing.assert_array_equal(rectangle_coverage(expected.shape, lower, upper), expected)
