"""Compare ordered snap-rounded paths and cells with the fixed-grid overlay."""

import unittest
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.cut_cells import crossing_cells
from outshine.geometry.cut_nodes import (
    CutRings,
    _contacts,
    _crossings,
    _grid_edges,
    _pixels,
    _split_order,
    cut_nodes,
    first_edges,
)


class CutNodesTest(unittest.TestCase):
    def test_snap_verification_preserves_pair_order_and_half_open_corners(self):
        a = np.array([[-2., -2.], [-2., 1.], [-2., -1.], [-2., .500001]])
        b = np.array([[2., 2.], [1., -2.], [1., 2.], [2., .500001]])
        order = np.array([2, 1, 0, 3])
        rows = np.zeros(4, dtype=int)

        def query(indices):
            if indices.ndim == 1:
                # No intervening cuts at the two corner contacts.
                return rows[:0], rows[:0]
            return rows, order

        def search(*args, **kwargs):
            return rows, order, order != 0

        for backend in (None, search, lambda *args, **kwargs: None):
            edges, points = _contacts(query, a, b, np.zeros((1, 2)), rows + 1, rows + 2, 1., backend)
            np.testing.assert_array_equal(edges, [1, 0])
            np.testing.assert_array_equal(points, [0, 0])

    def test_negative_half_grid_and_shallow_crossings_keep_robust_intersection(self):
        # Two half-grid ties, a very shallow crossing and a regular pair.
        a = np.array([[-2., 0.], [-1.5, -1.], [1., 0.], [1.5, -1.],
                      [0., 0.], [0., 1e-9], [0., 0.], [.25, -1.]])
        b = np.array([[0., 0.], [-1.5, 1.], [2., 0.], [1.5, 1.],
                      [2., 0.], [2., -1e-9], [1., 0.], [.25, 1.]])
        left = np.arange(0, len(a), 2)
        with patch.object(shapely, "intersection", wraps=shapely.intersection) as exact:
            xy = _crossings(None, a, b, 1., 0, lambda: (left, left + 1))
        self.assertEqual(len(exact.call_args.args[0]), 3)
        np.testing.assert_array_equal(xy, [[.25, 0.], [-1.5, 0.], [1.5, 0.], [1., 0.]])

    def test_first_edges_keeps_earliest_direction_across_rows_and_wide_ids(self):
        for count in (100_000, 3_000_000_000):
            high = count - 1
            start = np.array([[high, 1, 2], [2, high, 1], [high, 2, 1]])
            end = np.array([[1, 2, high], [1, 1, high], [2, 3, 2]])
            np.testing.assert_array_equal(
                first_edges(start, end, count),
                [True, True, True, False, False, False, False, True, False],
            )

    def test_split_order_keeps_full_precision_and_stable_ties(self):
        rng = np.random.default_rng(150)
        edge = rng.choice([0, 7, 499999], size=4096).astype(np.uint32)
        along = rng.choice([0., 1., np.nextafter(1., 2.), 1.0000000001, 1e12], size=len(edge))
        for value in (0., -0., -0.1):
            along[0] = value
            np.testing.assert_array_equal(_split_order(edge, along), np.lexsort((along, edge)))

    def check_paths(self, rings, edges):
        paths = cut_nodes(rings, edges, 1e-6)
        self.assertIsNotNone(paths)
        xy, sizes, vertices = paths
        unique, first, inverse = np.unique(vertices, return_index=True, return_inverse=True)
        np.testing.assert_array_equal(xy[first][inverse], xy)
        self.assertEqual(len(unique), len(np.unique(xy, axis=0)))
        lines = shapely.get_parts(shapely.union_all(np.r_[rings, edges], grid_size=1e-6))
        lines = lines[shapely.get_num_coordinates(lines) > 1]
        np.testing.assert_array_equal(sizes, shapely.get_num_coordinates(lines))
        np.testing.assert_array_equal(xy, shapely.get_coordinates(lines))

    def test_local_pixel_keys_match_axis_order_across_the_unsigned_limit(self):
        for axis in range(2):
            for span in (2**32 - 1, 2**32, 2**32 + 1):
                with self.subTest(axis=axis, span=span):
                    low = np.array([-7_000_000_000., -1_000_000_000.])
                    step = np.zeros(2)
                    step[axis] = span
                    xy = low + [step, [0., 0.], step, [.5, -.5], [0., 1.]]
                    hits = low + np.array([[0., 1.], [1., 1.]])
                    pixels, inverse, nodes = _pixels(xy, hits, 1.)
                    snapped = np.floor(np.vstack((xy, hits)) + .5)
                    expected, ids, counts = np.unique(
                        snapped, axis=0, return_inverse=True, return_counts=True,
                    )
                    np.testing.assert_array_equal(pixels, expected)
                    np.testing.assert_array_equal(inverse, ids[:len(xy)])
                    shared = counts > 1
                    shared[ids[len(xy):]] = True
                    np.testing.assert_array_equal(nodes, shared)

    def test_interleaved_splits_keep_empty_runs_bends_and_collapsed_edges_in_order(self):
        runs = shapely.linestrings([
            [(-4, 0), (4, 0), (4, 2)],
            [(3, 1), (-3, 1), (-3, 2)],
            [(-2, 4), (-1, 4), (1, 4)],
        ])
        cuts = shapely.MultiLineString([
            *([(x, -1), (x, 1.5)] for x in (2, -1, -2, 0, 1)),
            [(1, 3), (1.0000001, 3), (2, 3)],
        ])
        self.check_paths(runs, cuts)

    def test_reversed_duplicate_between_bends_preserves_later_run_offsets(self):
        runs = shapely.linestrings([
            [(0, 0), (1, 1), (2, 0), (3, 0)],
            [(3, 0), (2, 0), (1, -1), (0, -1)],
            [(4, 0), (5, 1), (6, 1), (7, 0)],
        ])
        # Exercise both distinct split points and a collapsed segment.
        for width in (1., .2e-6):
            cuts = shapely.LineString([(5.5, 0), (5.5, width), (5.5, 2)])
            self.check_paths(runs, cuts)

    def test_crossings_with_turns_and_reversed_overlaps(self):
        rings = shapely.linestrings([
            [(-3, 0), (3, 0)], [(2, 0), (-1, 0)], [(0, -3), (0, 2)],
        ])
        edges = shapely.LineString([(-3, 1), (-1, 0.0000002), (1, -1), (2, 1)])
        self.check_paths(rings, edges)

    def test_axis_overlaps_only_need_existing_snap_squares(self):
        for reverse in (False, True):
            lines = np.array([
                [(-5., 0.), (3., 0.)],
                [(6., 0.), (-2., 0.)],
                [(1., 0.), (-1., 0.)],
                [(0., -2.), (0., 2.)],
            ])
            if reverse:
                lines = lines[:, :, ::-1]
            rings = shapely.linestrings(lines[:1])
            edges = shapely.multilinestrings(lines[1:])
            with patch.object(shapely, "intersection", side_effect=AssertionError):
                self.check_paths(rings, edges)

    def test_corner_crossing_parallel_to_the_pixel_diagonal(self):
        # The sloping segment enters the upper-left corner of the origin's
        # snap square without touching its lower-left to upper-right diagonal.
        rings = shapely.linestrings([[(-2e-6, -1.2e-6), (1e-6, 1.8e-6)]])
        edge = shapely.LineString([(0, 0), (0, -3e-6)])
        self.check_paths(rings, edge)
        xy, _, _ = cut_nodes(rings, edge, 1e-6)
        self.assertEqual(np.count_nonzero((xy == 0).all(axis=1)), 3)

    def test_random_intersections(self):
        rng = np.random.default_rng(35)
        for _ in range(12):
            lines = shapely.linestrings(rng.uniform(-10, 10, (32, 2, 2)))
            self.check_paths(lines[:-1], lines[-1])

    def test_corner_contact_uses_the_intersection_before_snap_rounding(self):
        # The first diagonal touches a pixel corner. Its crossing with
        # the second diagonal changes which side the rounded pieces take.
        centre = np.array([-273.518970, -262.349224])
        diagonal = centre + np.array([[-7, -6], [7, 8]]) * 1e-6
        crossing = centre + [[-1, 1], [1, -1]] + np.array([-.992456648, -.001339856]) * 1e-6
        edges = shapely.MultiLineString([[centre, centre + [0, -.01]], crossing])
        self.check_paths(shapely.linestrings([diagonal.round(6)]), edges)

    def test_oblique_tangents_at_all_four_pixel_corners(self):
        edge = shapely.LineString([(0, 0), (0, -2e-6)])
        for i in (-1, 1):
            for j in (-1, 1):
                rings = shapely.linestrings([[(i * 1e-6, 0), (0, j * 1e-6)]])
                self.check_paths(rings, edge)

    def test_short_triangle_sides_can_collapse_or_keep_two_pixels(self):
        for width in (0.2e-6, 1.6e-6):
            ring = [(1, 0), (1 + width, 0), (0, 2), (1, 0)]
            self.check_paths(shapely.linestrings([ring]), shapely.LineString([(0, 1), (2, 1)]))

    def test_dense_ties_and_fully_collapsed_triangles_defer_to_overlay(self):
        edge = shapely.LineString([(0, 0), (0, -2e-6)])
        rings = shapely.linestrings([[(1e-6, 0), (0, 1e-6)]] * 40)
        self.assertIsNone(cut_nodes(rings, edge, 1e-6))
        ring = [(0, 0), (0.1e-6, 0), (0, 0.2e-6), (0, 0)]
        self.assertIsNone(cut_nodes(shapely.linestrings([ring]), edge, 1e-6))

    def test_nonuniform_grid_keeps_opposite_diagonals_and_spanning_edges_in_query(self):
        # Adjacent coordinates have unequal spacing. The positive diagonal
        # crosses the negative one and the long edge crosses a cell boundary.
        lines = np.array([
            [(0, 3), (2, 0)], [(2, 3), (2, 0)], [(5, 3), (2, 3)],
            [(0, 0), (2, 3)], [(0, 3), (5, 0)], [(5, 0), (2, 3)],
        ], dtype=float)
        np.testing.assert_array_equal(
            _grid_edges(lines[:, 0], lines[:, 1], 5),
            [True, True, True, False, False, False],
        )
        self.check_paths(shapely.linestrings(lines[:-1]), shapely.LineString(lines[-1]))

    def test_grid_without_external_cuts_keeps_shared_edges_once(self):
        rings = shapely.linestrings([
            [(0, 0), (3, 0), (0, 2), (0, 0)],
            [(3, 2), (0, 2), (3, 0), (3, 2)],
        ])
        self.check_paths(rings, shapely.LineString())

    def test_large_mesh_with_footprint(self):
        offsets = np.indices((46, 46)).reshape(2, -1).T
        triangles = np.array([[[0, 0], [1, 0], [0, 1], [0, 0]], [[1, 1], [0, 1], [1, 0], [1, 1]]])
        rings = shapely.linestrings((offsets[:, None, None] + triangles).reshape(-1, 4, 2))
        edges = shapely.box(1.32, 2.27, 37.55, 39.91).boundary
        border = shapely.union_all(np.r_[rings, edges], grid_size=1e-6)
        reference = shapely.get_parts(shapely.polygonize([border]))
        with patch.object(shapely, "union_all", side_effect=AssertionError):
            cells = crossing_cells(rings, edges, 1e-6)
        np.testing.assert_array_equal(shapely.to_wkb(cells), shapely.to_wkb(reference))

        packed = CutRings(shapely.get_coordinates(rings), shapely.get_num_coordinates(rings))
        with patch.object(CutRings, "lines", side_effect=AssertionError):
            cells = crossing_cells(packed, edges, 1e-6)
        np.testing.assert_array_equal(shapely.to_wkb(cells), shapely.to_wkb(reference))

    def test_packed_runs_recover_the_original_lines_on_overlay_fallback(self):
        rings = shapely.linestrings([[(i, 0), (i + .5, 0), (i, 1), (i, 0)] for i in range(128)])
        edges = shapely.LineString([(0., .25), (128., .25)])
        packed = CutRings(shapely.get_coordinates(rings), shapely.get_num_coordinates(rings))
        with patch("outshine.geometry.cut_cells.cut_nodes", return_value=None):
            expected = crossing_cells(rings, edges, 1e-6)
            actual = crossing_cells(packed, edges, 1e-6)
        np.testing.assert_array_equal(shapely.to_wkb(actual), shapely.to_wkb(expected))

    def test_medium_mesh_with_single_grid_steps_keeps_the_overlay_order(self):
        # A one-micron chamfer already on the grid has two fixed endpoints.
        outline = np.array([[0, 0], [1, 0], [1, .999999], [.999999, 1], [0, 1], [0, 0]])
        edges = shapely.LineString([(-1, .4), (64, .4)])
        for rows in (4, 16):
            with self.subTest(rows=rows):
                shifts = np.indices((rows, 32)).reshape(2, -1).T * 2
                rings = shapely.linestrings(np.round(outline + shifts[:, None], 6))
                border = shapely.union_all(np.r_[rings, edges], grid_size=1e-6)
                reference = shapely.get_parts(shapely.polygonize([border]))
                with patch.object(shapely, "union_all", side_effect=AssertionError):
                    cells = crossing_cells(rings, edges, 1e-6)
                np.testing.assert_array_equal(shapely.to_wkb(cells), shapely.to_wkb(reference))

    def test_sub_grid_slivers_and_ambiguous_corners_defer_to_overlay(self):
        edge = shapely.LineString([(0, 0), (0, 1)])
        for line in [[(1, 0), (1.0000001, 0)], [(-1, 0.0000005), (1, 0.0000005)]]:
            self.assertIsNone(cut_nodes(shapely.linestrings([line]), edge, 1e-6))
