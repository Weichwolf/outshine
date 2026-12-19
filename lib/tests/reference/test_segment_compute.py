"""Compare offscreen segment searches with ordered CPU terrain cuts."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.cut_nodes import cut_nodes
from outshine.geometry.segment_crossings import grid_crossings, segment_grid
from outshine.rendering.compute import supports_compute
from outshine.rendering.image import gl_context


class SegmentComputeTest(unittest.TestCase):
    def setUp(self):
        try:
            from outshine.rendering.segment_compute import segment_compute
        except ImportError as error:
            self.skipTest(f"OpenGL unavailable: {error}")
        self.compute = segment_compute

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
            self.assertIsNone(segment_grid.get())

    def test_ordered_paths_with_shared_corners_and_diagonal_cuts(self):
        xy = np.indices((40, 40)).reshape(2, -1).T - 20
        rings = np.array([[[0, 0], [1, 0], [0, 1], [0, 0]], [[1, 1], [0, 1], [1, 0], [1, 1]]])
        terrain = shapely.linestrings((xy[:, None, None] + rings).reshape(-1, 4, 2))
        edge = shapely.LineString([(-19, -18), (0, 0), (1.2, 11.5), (17.01, -4.5)])
        expected = cut_nodes(terrain, edge, 1e-6)
        self.assertIsNotNone(expected)
        with self.compute(self.context()), patch("outshine.geometry.cut_nodes.bounded_pairs", side_effect=AssertionError):
            for _ in range(2):
                actual = cut_nodes(terrain, edge, 1e-6)
                for a, b in zip(actual, expected, strict=True):
                    np.testing.assert_array_equal(a, b)
        self.assertIsNone(segment_grid.get())

    def test_face_hits_with_tangencies_and_both_windings(self):
        xy = np.indices((96, 96)).reshape(2, -1).T
        faces = xy[:, None, :] + np.array([[0., 0.], [1., 0.], [0., 1.]])
        faces[::2] = faces[::2, ::-1]
        rng = np.random.default_rng(313)
        lines = rng.uniform(3, 90, (800, 1, 2)) + rng.uniform(-2, 2, (800, 2, 2))
        lines[:4] = [
            [(0., 0.), (1., 0.)], [(0., 1.), (1., 0.)],
            [(0.5, np.nextafter(1.5, 2.)), (1., 2.)], [(0.5, np.nextafter(2.5, 2.)), (1., 3.)],
        ]
        _, touched = shapely.STRtree(shapely.polygons(faces)).query(shapely.linestrings(lines), predicate="intersects")
        expected = np.zeros(len(faces), dtype=bool)
        expected[touched] = True
        with self.compute(self.context()):
            np.testing.assert_array_equal(grid_crossings(faces, lines), expected)

    def test_overloaded_grid_discards_partial_results(self):
        lines = np.tile([[-10., -10.], [10., 10.]], (1024, 1, 1))
        faces = np.tile([[0., 0.], [1., 0.], [0., 1.]], (8192, 1, 1))
        with self.compute(self.context()):
            self.assertIsNone(grid_crossings(faces, lines))
