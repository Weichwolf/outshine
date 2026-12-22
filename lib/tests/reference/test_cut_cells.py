"""A noded mesh must retain every GEOS shell, hole, first corner and ordering."""

import unittest
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.cut_cells import _batched_cells, _line_cells, cut_cells


class CutCellsTest(unittest.TestCase):
    def check_network(self, lines):
        border = shapely.union_all(lines, grid_size=1e-6)
        reference = shapely.get_parts(shapely.polygonize([border]))
        result = _batched_cells(border)
        self.assertIsNotNone(result)
        np.testing.assert_array_equal(shapely.to_wkb(result), shapely.to_wkb(reference))
        return result

    def test_indexed_bent_paths_preserve_shell_and_hole_order(self):
        # The two arcs have different first and last tangents. Reverse the
        # inner loop and exercise both short and densely sampled lines.
        for steps in (2, 16):
            x = np.linspace(0, 8, steps + 1)
            y = np.minimum(x, 8 - x)
            lines = shapely.linestrings(np.stack((
                np.column_stack((x, y)), np.column_stack((x, -y)),
                np.column_stack((2 + x / 2, y / 2))[::-1],
                np.column_stack((2 + x / 2, -y / 2)),
            )))
            xy = shapely.get_coordinates(lines)
            _, nodes = np.unique(xy, return_inverse=True, axis=0)
            cells = _line_cells(xy, shapely.get_num_coordinates(lines), nodes.ravel())
            reference = shapely.get_parts(shapely.polygonize(lines))
            self.assertEqual(shapely.get_num_interior_rings(reference).sum(), 1)
            self.assertTrue(shapely.equals_exact(cells, reference, 0).all())

    def test_nested_islands_inside_adjacent_cells_and_a_turning_loop(self):
        grid = [
            shapely.LineString([(x, 0), (x, 15)]) for x in (0, 5, 10, 15)
        ] + [
            shapely.LineString([(0, y), (15, y)]) for y in (0, 5, 10, 15)
        ]
        # The only graph node on the inner loop is not its leftmost coordinate.
        loop = shapely.LineString([(9, 7), (8, 9), (6, 8), (6, 6), (8, 6), (9, 7)])
        island = shapely.box(7, 7, 7.5, 7.5).boundary
        result = self.check_network([*grid, loop, island])
        self.assertEqual(shapely.get_num_interior_rings(result).sum(), 2)

    def test_nested_long_walks_index_only_their_exteriors(self):
        # Both directions of each ring survive the short cycle pass.
        # Keep a witness for each exterior after accepting the long shells.
        angle = np.arange(24) * (2 * np.pi / 24)
        ring = np.column_stack((np.cos(angle), np.sin(angle)))
        edges = np.stack((ring, np.roll(ring, -1, axis=0)), axis=1)
        lines = shapely.linestrings(np.concatenate([edges * r for r in (9, 6, 3)]))
        order = np.random.default_rng(561).permutation(len(lines))
        with patch.object(shapely, "STRtree", wraps=shapely.STRtree) as tree:
            result = self.check_network(lines[order])
            self.assertEqual(len(tree.call_args.args[0]), 3)
        self.assertEqual(shapely.get_num_interior_rings(result).sum(), 2)

    def test_concave_turns_dangles_cut_edges_and_shared_vertices(self):
        lines = [
            shapely.box(0, 0, 10, 10).boundary,
            shapely.box(3, 3, 4, 4).boundary,
            shapely.box(4, 4, 5, 5).boundary,
            shapely.LineString([(0, 3), (3, 3)]),
            shapely.LineString([(1, 1), (1, 2)]),
            shapely.LineString([(0, 7), (2, 7), (3, 8), (6, 6), (10, 7)]),
            shapely.LineString([(6, 0), (6, 6), (6, 10)]),
        ]
        self.check_network(lines)
        self.check_network([shapely.reverse(line) for line in reversed(lines)])

    def test_bent_dangle_cannot_close_a_face_but_two_arcs_can(self):
        cells = self.check_network([
            shapely.LineString([(0, 0), (1, 1), (2, 0)]),
            shapely.LineString([(4, 0), (5, 1), (6, 0)]),
            shapely.LineString([(4, 0), (5, -1), (6, 0)]),
        ])
        self.assertEqual(len(cells), 1)
        self.assertEqual(cells[0].area, 2)

    def test_tiny_shell_far_from_origin_uses_robust_orientation(self):
        corners = np.array([[0., 0.], [.0003, 0.], [.0003, .0001], [0., .0001]])
        corners += [8000., -9000.]
        segments = shapely.linestrings(np.stack((corners, np.roll(corners, 1, axis=0)), axis=1))
        with patch.object(shapely, "is_ccw", wraps=shapely.is_ccw) as orientation:
            cells = self.check_network(segments)
        self.assertTrue(orientation.called)
        self.assertEqual(len(cells), 1)

    def test_interleaved_cycles_across_the_eight_edge_limit(self):
        lines = []
        for size in (8, 9):
            angle = np.arange(size) * (2 * np.pi / size)
            xy = np.column_stack((np.cos(angle) + 4 * size, np.sin(angle)))
            lines.extend(shapely.linestrings(np.stack((xy, np.roll(xy, 1, axis=0)), axis=1)))
        order = np.random.default_rng(91).permutation(len(lines))
        cells = self.check_network([lines[i] if i % 2 else shapely.reverse(lines[i]) for i in order])
        self.assertEqual(len(cells), 2)

    def test_disjoint_walks_finish_after_the_longest_cycle(self):
        lines = []
        for i, size in enumerate((9, 12, 16, 17) * 8):
            angle = np.arange(size) * (2 * np.pi / size)
            xy = np.column_stack((np.cos(angle) + 4 * i, np.sin(angle)))
            lines.extend(shapely.linestrings(np.stack((xy, np.roll(xy, 1, axis=0)), axis=1)))
        order = np.random.default_rng(32).permutation(len(lines))
        self.assertEqual(len(self.check_network([lines[i] for i in order])), 32)

    def test_long_adjacent_shells_need_only_the_reference_polygonization(self):
        # Interleave both directions and preserve intermediate bends within a line.
        height = 99
        lines = [
            shapely.LineString([(x, y), (x + .1, y + .4), (x, y + 1)])
            for x in (0, 2, 4) for y in range(height)
        ] + [
            shapely.LineString([(x, y), (x + 2, y)]) for x in (0, 2) for y in (0, height)
        ]
        order = np.random.default_rng(716).permutation(len(lines))
        lines = [lines[i] if i % 2 else shapely.reverse(lines[i]) for i in order]
        with patch.object(shapely, "polygonize", wraps=shapely.polygonize) as polygonize:
            result = self.check_network(lines)
            polygonize.assert_called_once()  # check_network builds the GEOS reference.
        self.assertEqual(len(result), 2)

        # A detached island needs hole assignment. A bridge into the same
        # island instead repeats a node on the walk around the left face.
        island = shapely.box(.5, 2, 1, 3).boundary
        for extra in ([island], [island, shapely.LineString([(0, 2), (.5, 2)])]):
            result = self.check_network([*lines, *extra])
            self.assertEqual(shapely.get_num_interior_rings(result).sum(), 1)

    def test_single_line_loop_needs_polygonization_even_beside_simple_walks(self):
        angle = np.arange(16) * np.pi / 8
        ring = np.column_stack((np.cos(angle), np.sin(angle)))
        edges = shapely.linestrings(np.stack((ring, np.roll(ring, -1, axis=0)), axis=1))
        lines = np.r_[edges, shapely.box(2, 2, 3, 3).boundary]
        full = shapely.get_parts(shapely.polygonize(lines))
        actual = _line_cells(shapely.get_coordinates(lines), shapely.get_num_coordinates(lines))
        np.testing.assert_array_equal(shapely.to_wkb(actual), shapely.to_wkb(full))
        self.assertEqual(len(actual), 2)

    def test_crossed_and_disconnected_networks(self):
        rng = np.random.default_rng(27)
        for _ in range(5):
            self.check_network(shapely.linestrings(rng.uniform(-10, 10, (40, 2, 2))))

    def test_residual_chains_keep_original_ring_starts_and_islands(self):
        height = 240
        lines = [
            [(x, y), (x + .1, y + .5), (x, y + 1)]
            for x in (0, 4, 8) for y in range(height)
        ] + [
            [(x, y), (x + 4, y)] for x in (0, 4) for y in (0, height)
        ]
        # A dangling branch and a bridge to an island both force repeated
        # nodes. The other island is one closed line with a single node.
        lines.extend([
            [(0, 30), (1, 30)],
            [(4, 40), (5, 40)],
            [(5, 40), (6, 40), (6, 41), (5, 41), (5, 40)],
            [(1, 60), (2, 60), (2, 61), (1, 61), (1, 60)],
        ])
        rng = np.random.default_rng(412)
        for order in (np.arange(len(lines)), rng.permutation(len(lines))):
            paths = [lines[i] if i % 2 else lines[i][::-1] for i in order]
            expected = shapely.get_parts(shapely.polygonize([shapely.MultiLineString(paths)]))
            sizes = np.array([len(path) for path in paths])
            with patch.object(shapely, "polygonize", wraps=shapely.polygonize) as polygonize:
                result = _line_cells(np.concatenate(paths), sizes)
            self.assertLess(len(polygonize.call_args.args[0]), len(lines) * .75)
            np.testing.assert_array_equal(shapely.to_wkb(result), shapely.to_wkb(expected))

    def test_remote_exteriors_skip_polygonization_but_nested_walks_remain(self):
        # Most components are complete. One shell needs a detached hole
        # and another has a bridge leading to a loop and a second island.
        x = np.arange(160) * 12.
        corners = shapely.get_coordinates(shapely.box(x, 0, x + 10, 10)).reshape(-1, 5, 2)
        edges = np.stack((corners[:, :-1], corners[:, 1:]), axis=2)
        lines = list(shapely.linestrings(edges.reshape(-1, 2, 2)))
        lines.extend([
            shapely.box(2, 2, 3, 3).boundary,
            shapely.LineString([(12, 0), (13, 1), (14, 2)]),
            shapely.box(14, 2, 15, 3).boundary,
            shapely.box(17, 5, 18, 6).boundary,
            shapely.LineString([(24, 0), (23, -1)]),
        ])
        order = np.random.default_rng(3999).permutation(len(lines))
        with patch.object(shapely, "polygonize", wraps=shapely.polygonize) as polygonize:
            result = self.check_network([lines[i] for i in order])
        self.assertEqual(shapely.get_num_interior_rings(result).sum(), 3)
        self.assertEqual(polygonize.call_count, 2)
        self.assertLess(len(polygonize.call_args.args[0]), 32)

    def test_nearly_coincident_rays_defer_to_geos(self):
        border = shapely.MultiLineString([
            [(0, 0), (100, 1)], [(0, 0), (100, 1 + 1e-13)], [(0, 0), (-1, 0)],
        ])
        self.assertIsNone(_batched_cells(border))

    def test_shared_vertex_ids_preserve_ray_order_or_defer_ambiguous_turns(self):
        # Large vertex IDs can round nearby directions to the same sort key.
        ids = np.array([4_000_000, 2, 4_000_000, 3, 4_000_000, 1, 2, 3, 3, 1])
        xy = np.array([
            [0, 0], [100, 1], [0, 0], [100, 2], [0, 0], [-2, 0],
            [100, 1], [100, 2], [100, 2], [-2, 0],
        ], dtype=float)
        sizes = np.full(5, 2)
        baseline = _line_cells(xy, sizes)
        self.assertEqual(len(baseline), 2)
        actual = _line_cells(xy, sizes, ids)
        np.testing.assert_array_equal(shapely.to_wkb(actual), shapely.to_wkb(baseline))
        xy[ids == 3, 1] = 1 + 1e-13
        self.assertIsNone(_line_cells(xy, sizes, ids))

    def test_large_mesh_skips_rebuilding_the_perimeter(self):
        size = 128
        a, b = np.indices((size, size + 1)).reshape(2, -1)
        edges = np.stack((np.column_stack((a, b)), np.column_stack((a + 1, b))), axis=1)
        lines = shapely.linestrings(np.concatenate((edges, edges[:, :, ::-1])))
        border = shapely.multilinestrings(lines)
        reference = shapely.get_parts(shapely.polygonize([border]))
        with patch.object(shapely, "polygonize", wraps=shapely.polygonize) as polygonize:
            result = cut_cells(border)
            polygonize.assert_not_called()
        np.testing.assert_array_equal(shapely.to_wkb(result), shapely.to_wkb(reference))
