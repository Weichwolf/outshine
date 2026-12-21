"""Check exact mesh row grouping across the CPU and offscreen GL paths."""

import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.geometry.mesh_buffers import (
    grouped_positions,
    index_triangles,
    ordered_rows,
    row_leaders,
)
from outshine.geometry.normals import _weld_groups, normal_sums, vertex_normals
from outshine.rendering.compute import supports_compute
from outshine.rendering.image import gl_context
from outshine.terrain.surface_relief import indexed_boundary_distance


class MeshComputeTest(unittest.TestCase):
    def setUp(self):
        try:
            from outshine.rendering.mesh_compute import mesh_compute
        except ImportError as error:
            self.skipTest(f"OpenGL unavailable: {error}")
        self.compute = mesh_compute

    def context(self):
        try:
            ctx = gl_context()
        except Exception as error:  # noqa: BLE001 - platform-specific glcontext errors
            self.skipTest(f"OpenGL unavailable: {error}")
        self.addCleanup(ctx.release)
        if not supports_compute(ctx):
            self.skipTest("OpenGL compute unavailable")
        return ctx

    def test_no_compute_keeps_cpu_path(self):
        with self.compute(SimpleNamespace(version_code=410)):
            self.assertIsNone(row_leaders.get())
            self.assertIsNone(normal_sums.get())

    def test_normal_sums_keep_face_and_corner_order_across_dispatches(self):
        ctx = self.context()
        rng = np.random.default_rng(3491)
        vertices = rng.normal(size=(18001, 4))[:, :3]
        faces = rng.integers(0, len(vertices) - 1, (65539, 3))[:, ::-1]
        faces[:11] = 0
        expected = vertex_normals(vertices, faces)
        with self.compute(ctx):
            self.assertIsNotNone(normal_sums.get()(vertices, faces))
            for _ in range(3):
                np.testing.assert_array_equal(vertex_normals(vertices, faces), expected, strict=True)
        self.assertIsNone(normal_sums.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_overloaded_normal_chain_retries_on_cpu_and_rejects_invalid_indices(self):
        ctx = self.context()
        rng = np.random.default_rng(3999)
        vertices = rng.normal(size=(70000, 3))
        faces = rng.integers(1, len(vertices), (65536, 3))
        faces[:257, 1] = 0
        expected = vertex_normals(vertices, faces)
        with self.compute(ctx):
            sums = normal_sums.get()
            self.assertIsNone(sums(vertices, faces))
            np.testing.assert_array_equal(vertex_normals(vertices, faces), expected, strict=True)
            faces[:257, 1] = np.arange(257)
            self.assertIsNotNone(sums(vertices, faces))
            for value in (-1, len(vertices), 2**32):
                faces[0, 0] = value
                self.assertIsNone(sums(vertices, faces))
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_repeated_strided_corners_keep_sorted_indices_and_earliest_row(self):
        ctx = self.context()
        rng = np.random.default_rng(243)
        rows = rng.normal(size=(24000, 4))
        rows[0, :3] = [-0., 2., 4.]
        rows[1, :3] = [+0., 2., 4.]
        rows[2, :3] = [+0., 2., np.nextafter(4., 5.)]
        repeated = np.vstack((rows, rows[rng.integers(0, len(rows), 70001)]))
        for width in (2, 3):
            points = repeated[:, :width]
            expected = ordered_rows(points)
            with self.compute(ctx):
                for _ in range(2):
                    actual = grouped_positions(points, sorted_rows=True)
                    self.assertIsNotNone(actual)
                    for a, b in zip(actual, expected, strict=True):
                        np.testing.assert_array_equal(a, b, strict=True)
        self.assertIsNone(row_leaders.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_distance_queries_scatter_back_to_repeated_and_unique_samples(self):
        ctx = self.context()
        rng = np.random.default_rng(391)
        points = rng.uniform(-100, 100, (70003, 2))
        distance = indexed_boundary_distance(shapely.box(-32, -31, 52, 40).boundary)
        for xy in (points, np.vstack((points, points[::-1]))):
            for project in (False, True):
                expected = distance(xy, 6.0, project=project)
                with self.compute(ctx):
                    actual = distance(xy, 6.0, project=project)
                if project:
                    for a, b in zip(actual, expected, strict=True):
                        np.testing.assert_array_equal(a, b, strict=True)
                else:
                    np.testing.assert_array_equal(actual, expected, strict=True)

    def test_bank_vertices_keep_identical_cpu_and_gpu_numbering(self):
        ctx = self.context()
        rng = np.random.default_rng(3491)
        rows = rng.normal(size=(24000, 3))
        rows[:3] = [[-0., 1., 2.], [0., 1., 2.], [0., 1., np.nextafter(2., 3.)]]
        points = np.tile(rows, (3, 1))
        faces = np.arange(len(points)).reshape(-1, 3)
        expected, indices = index_triangles(points, faces, sorted_rows=False)
        self.assertEqual(len(expected), len(rows) - 1)
        with self.compute(ctx):
            self.assertIsNotNone(grouped_positions(points, sorted_rows=False))
            vertices, actual = index_triangles(points, faces, sorted_rows=False)
        np.testing.assert_array_equal(vertices.view(np.int64), expected.view(np.int64))
        np.testing.assert_array_equal(actual, indices)
        np.testing.assert_array_equal(vertices[actual], points[faces])

    def test_integer_weld_keys_keep_all_bits_and_first_appearance(self):
        ctx = self.context()
        rng = np.random.default_rng(314)
        rows = rng.integers(-10000, 10000, (23000, 3))
        rows[:3] = [[0, 0, 0], [0, 0, -(1 << 63)], [0, 0, (1 << 63) - 1]]
        keys = np.tile(rows, (4, 1))
        with self.compute(ctx):
            first, index = _weld_groups(keys)
            np.testing.assert_array_equal(first, np.arange(len(rows)))
            np.testing.assert_array_equal(index, np.arange(len(keys)) % len(rows))

    def test_colliding_and_nonfinite_rows_fall_back(self):
        ctx = self.context()
        # Cancel the consecutive low-word terms of the polynomial hash.
        keys = np.zeros((65536, 2), dtype=np.int64)
        keys[:, 0] = np.arange(len(keys))
        keys[:, 1] = (len(keys) - keys[:, 0]) * 31**2
        expected = ordered_rows(keys)
        with self.compute(ctx):
            self.assertIsNone(grouped_positions(keys, sorted_rows=True))
            for a, b in zip(ordered_rows(keys), expected, strict=True):
                np.testing.assert_array_equal(a, b, strict=True)
            points = keys.astype(float)
            points[0, 1] = np.nan
            self.assertIsNone(grouped_positions(points, sorted_rows=True))
