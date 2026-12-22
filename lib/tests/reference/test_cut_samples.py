"""Keep the polygonized cut as the oracle for numeric face batches."""

import unittest
from contextlib import nullcontext
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.cut_cells import _line_cells
from outshine.geometry.cut_samples import CutSamples, _scan, check_islands
from outshine.geometry.segment_crossings import triangle_parents
from outshine.geometry.triangle_projection import (
    _cell_triangles,
    _simple_pentagons,
    project_triangles,
    triangulate_polygons,
)


class CutSamplesTest(unittest.TestCase):
    def test_island_search_keeps_closed_bounds_and_packed_order(self):
        # The small case fits the X sweep. In the large case every ring
        # spans every witness column, requiring the bounded grid query.
        for size in (7, 1025):
            heads = np.arange(size)
            rings = np.array([[0., 0.], [0., 1.], [2., 0.]]) + np.column_stack(
                (np.zeros(size), 2 * heads)
            )[:, None, :]
            pieces = rings[:, None, [0, 2, 1]]
            batches = [(heads, rings, pieces)]
            polygons = np.empty(size, dtype=object)
            # Alternate left/top and right/bottom ties. Many witnesses
            # share an X coordinate, in reverse order along Y.
            witnesses = rings[::2, 1].copy()
            witnesses[1::2] = rings[2::4, 2]
            check_islands(batches, witnesses[::-1], polygons)
            np.testing.assert_array_equal(shapely.is_missing(polygons), heads % 2 == 1)
            for actual, original in zip(batches[0], (heads, rings, pieces), strict=True):
                np.testing.assert_array_equal(actual, original[1::2])

    def test_concave_cells_keep_the_widest_scan_span_and_ordered_ears(self):
        pentagon = np.array([[0., 0.], [0., 4.], [1., .75], [3., 3.], [3., 0.]])
        quad = np.array([[0., 0.], [0., 4.], [1., 1.25], [3., 3.]])
        for ring in (quad, pentagon):
            rings = np.stack([np.roll(ring, i, axis=0) for i in range(len(ring))])
            expected = shapely.point_on_surface(shapely.polygons(rings))
            np.testing.assert_array_equal(_scan(rings), shapely.get_coordinates(expected))

        # The crossed walk also has three clockwise triangles, but the fan
        # wraps more than once around the shared corner.
        rows, triangles = _simple_pentagons(np.stack((pentagon, pentagon[[0, 3, 2, 1, 4]])))
        np.testing.assert_array_equal(rows, [0])
        expected, _ = triangulate_polygons([shapely.Polygon(pentagon)])
        np.testing.assert_array_equal(triangles[0], expected)

    def test_bent_and_split_pentagons_match_polygonization_and_corner_order(self):
        x = np.arange(321, dtype=float)
        bottom = np.column_stack((x, x * 0))
        top = bottom + [.125, 2.]
        peak = bottom[:-1] + [.45, 2.5]
        sides = shapely.linestrings(np.stack((bottom, top), axis=1))
        base = shapely.linestrings(np.stack((bottom[:-1], bottom[1:]), axis=1))
        roof = np.stack((top[:-1], peak, top[1:]), axis=1)
        # The same pentagon can have four graph edges with one bend or
        # five straight edges. Reverse alternate arcs to test both walks.
        roof[::2] = roof[::2, ::-1]
        island = shapely.box(160.25, .5, 160.5, 1.).boundary
        for upper in (roof, roof[:, [0, 1, 1, 2]].reshape(-1, 2, 2)):
            lines = np.r_[sides, base, shapely.linestrings(upper), island]
            full = shapely.get_parts(shapely.polygonize(lines))
            batch = _line_cells(
                shapely.get_coordinates(lines), shapely.get_num_coordinates(lines), compact=True,
            )
            self.assertIsInstance(batch, CutSamples)
            self.assertGreater((batch.counts == 3).sum(), 300)
            self.assertEqual(len(batch.triangles), batch.counts.sum())
            self.assertEqual(shapely.get_num_interior_rings(full).sum(), 1)
            np.testing.assert_array_equal(
                batch.points, shapely.get_coordinates(shapely.point_on_surface(full)),
            )
            rows = np.r_[np.arange(len(full))[::-1], 4, 160, 4]
            actual = batch.triangulate(rows, _cell_triangles)
            for result, expected in zip(actual, triangulate_polygons(full[rows]), strict=True):
                np.testing.assert_array_equal(result, expected)

            # A material group can select only numeric cells or only holes.
            # Neither group needs to merge two triangle streams.
            packed = np.flatnonzero(batch.counts)
            holes = np.flatnonzero(shapely.get_num_interior_rings(full))
            for selected, triangulate in ((packed[::-1], self.fail), (np.repeat(holes, 2), _cell_triangles)):
                actual = batch.triangulate(selected, triangulate)
                expected = triangulate_polygons(full[selected])
                for values, reference in zip(actual, expected, strict=True):
                    np.testing.assert_array_equal(values, reference)

    def test_convex_scan_matches_horizontal_vertical_and_thin_rings(self):
        points = np.array([
            [(0, 0), (0, 2), (1, 1)],
            [(0, 0), (0, 1), (1, 1)],
            [(0, 0), (.000001, 1), (.000003, 2)],
            [(0, 0), (2, 1), (5, 1)],
        ], dtype=float)
        for origin in (0, 8290):
            rings = points + origin
            expected = shapely.get_coordinates(shapely.point_on_surface(shapely.polygons(rings)))
            np.testing.assert_array_equal(_scan(rings), expected)

    def test_mixed_cells_preserve_holes_samples_and_repeated_parent_order(self):
        # Shear the grid into noncyclic quads, then split half into triangles.
        size = 24
        x, y = np.indices((size + 1, size + 1))
        points = np.stack((x + .25 * y, y), axis=-1)
        lines = np.concatenate([
            np.stack((points[:-1], points[1:]), axis=-2).reshape(-1, 2, 2),
            np.stack((points[:, :-1], points[:, 1:]), axis=-2).reshape(-1, 2, 2),
            np.stack((points[:12, :-1], points[1:13, 1:]), axis=-2).reshape(-1, 2, 2),
        ])
        island = shapely.box(16.4, 1.1, 16.6, 1.3).boundary
        edges = shapely.get_parts(shapely.union_all(np.r_[shapely.linestrings(lines), island]))
        xy, sizes = shapely.get_coordinates(edges), shapely.get_num_coordinates(edges)
        full = _line_cells(xy, sizes)
        self.assertEqual(shapely.get_num_interior_rings(full).sum(), 1)
        samples = shapely.point_on_surface(full)
        rows = np.r_[np.arange(len(full))[::-1], 0, 3, 0]
        expected = triangulate_polygons(full[rows])
        ground = np.array([[[-1., -1.], [100., -1.], [-1., 100.]]])
        for fallback in (False, True):
            overflow = patch("outshine.geometry.cut_samples.PointGrid.pairs", return_value=None)
            with overflow if fallback else nullcontext():
                batch = _line_cells(xy, sizes, compact=True)
            self.assertIsInstance(batch, CutSamples)
            if not fallback:
                self.assertGreater((batch.counts == 1).sum(), 500)
                self.assertGreater((batch.counts == 2).sum(), 200)
            np.testing.assert_array_equal(batch.points, shapely.get_coordinates(samples))
            np.testing.assert_array_equal(
                triangle_parents(ground, None, batch.points), triangle_parents(ground, None, samples),
            )
            planes = np.repeat(np.dstack((ground, np.ones((1, 3)))), len(full), axis=0)
            vertices, faces = project_triangles(batch, planes)
            np.testing.assert_array_equal(vertices[faces, :2], triangulate_polygons(full)[0])
            actual = batch.triangulate(rows, _cell_triangles)
            for a, b in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(a, b)
