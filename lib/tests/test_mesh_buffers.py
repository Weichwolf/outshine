"""Check coordinate ordering, referenced subsets and first-corner ownership."""

import unittest

import numpy as np
from outshine.geometry.mesh_buffers import (
    compact_mesh,
    grouped_rows,
    index_triangles,
    weld_triangle_corners,
)


class TriangleIndexing(unittest.TestCase):
    def test_groups_preserve_label_and_face_order_on_interleaved_surfaces(self):
        labels = np.random.default_rng(441).integers(-10, 1500, 8192, dtype=np.int32)
        for values in (labels[:0], labels[:1], labels[::3], labels, np.zeros(128, dtype=int)):
            groups = list(grouped_rows(values))
            self.assertEqual([key for key, _ in groups], list(np.unique(values)))
            for key, rows in groups:
                np.testing.assert_array_equal(rows, np.flatnonzero(values == key))

    def test_index_preserves_triangle_order_and_drops_unused_vertices(self):
        for dtype in (np.float32, np.float64, np.int64):
            points = np.array([
                [3, -1, 0], [0, 1, 4], [3, -1, 0], [0, 1, -4], [0, 0, 0],
            ], dtype=dtype)
            faces = np.array([[2, 0, 1], [1, 3, 2], [2, 3, 3]], dtype=np.int32)
            for v in (points, np.tile(points, (50, 1))):
                for subset in (faces, faces[:1], faces[:0]):
                    vertices, indices = index_triangles(v, subset)
                    expected, inverse = np.unique(
                        v[subset].reshape(-1, 3), axis=0, return_inverse=True
                    )
                    np.testing.assert_array_equal(vertices, expected, strict=True)
                    np.testing.assert_array_equal(indices, inverse.reshape(subset.shape), strict=True)
                    kept, ids = compact_mesh(v, subset)
                    np.testing.assert_array_equal(kept, v[np.unique(subset)], strict=True)
                    np.testing.assert_array_equal(kept[ids], v[subset], strict=True)

    def test_compaction_reuses_only_dense_inputs_when_requested(self):
        points = np.arange(12.).reshape(4, 3)
        faces = np.array([[3, 1, 2], [2, 1, 0]], dtype=np.int32)
        vertices, indices = compact_mesh(points, faces, copy=False)
        self.assertIs(vertices, points)
        self.assertIs(indices, faces)
        vertices, indices = compact_mesh(points, faces)
        self.assertFalse(np.shares_memory(vertices, points))
        self.assertFalse(np.shares_memory(indices, faces))
        self.assertEqual(indices.dtype, np.intp)
        vertices, indices = compact_mesh(points, faces[:1], copy=False)
        self.assertEqual(len(vertices), 3)
        np.testing.assert_array_equal(vertices[indices], points[faces[:1]])

    def test_unsorted_weld_compares_exact_xyz_including_hash_collisions(self):
        # Swapping the hash multipliers cancels the first two terms.
        collision = np.array([19349663, 73856093, 0], dtype=np.int64).view(float)
        points = np.array([[5., 4., 3.], collision, [-0., 0., 0.], [0., 0., 0.]])
        repeated = np.tile(points, (3000, 1))
        faces = np.arange(len(repeated)).reshape(-1, 3)
        vertices, indices = index_triangles(repeated, faces, sorted_rows=False)
        np.testing.assert_array_equal(vertices.view(np.int64), points[:3].view(np.int64))
        np.testing.assert_array_equal(vertices[indices], repeated[faces])

    def test_index_retains_extra_channels_and_close_but_distinct_points(self):
        points = np.zeros((5, 4))
        points[1, 3] = 1
        points[2, 2] = np.nextafter(0., 1.)
        faces = np.array([[2, 4, 3], [0, 1, 2]])
        vertices, indices = index_triangles(points, faces)
        np.testing.assert_array_equal(vertices, points[:3])
        np.testing.assert_array_equal(indices, [[2, 0, 0], [0, 1, 2]])

    def test_welding_keeps_the_first_position_in_each_rounded_cell(self):
        corners = np.array([
            [1.2, 0., 0.], [-1., 0., 0.], [1., 0., 0.],
            [-1.2, 0., 0.], [0., 0., 1.], [1.3, 0., 0.],
        ])
        vertices, faces = weld_triangle_corners(corners, 1.)
        np.testing.assert_array_equal(vertices, corners[[1, 4, 0]])
        np.testing.assert_array_equal(faces, [[2, 0, 2], [0, 1, 2]])

    def test_repeated_missing_coordinates_keep_individual_corner_indices(self):
        points = np.array([[0., 1., np.nan], [1., 1., 2.]])
        faces = np.array([[0, 1, 0], [1, 0, 1]])
        vertices, indices = index_triangles(points, faces)
        self.assertEqual(len(vertices), 4)
        self.assertEqual(len(np.unique(indices[faces == 0])), 3)
        np.testing.assert_array_equal(vertices[indices], points[faces])
