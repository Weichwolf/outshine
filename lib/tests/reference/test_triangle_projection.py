"""A split surface must retain the affine fields of its own parent face."""

import unittest
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.triangle_projection import (
    _cell_triangles,
    _simple_pentagons,
    project_groups,
    project_triangles,
    triangulate_polygons,
)


class TriangleProjection(unittest.TestCase):
    def test_concave_quads_preserve_ear_order_at_each_reflex_corner(self):
        ring = np.array([[0., 0.], [0., 3.], [1., .5], [3., 0.]])
        cells = shapely.polygons([np.roll(ring, i % 4, axis=0) + [i, 0.] for i in range(128)])
        expected = triangulate_polygons(cells)
        with patch.object(shapely, "constrained_delaunay_triangles", wraps=shapely.constrained_delaunay_triangles) as cdt:
            triangles, owners = _cell_triangles(cells)
        self.assertFalse(any(len(call.args[0]) for call in cdt.call_args_list))
        np.testing.assert_array_equal(triangles, expected[0])
        np.testing.assert_array_equal(owners, expected[1])

    def test_pentagon_flips_match_delaunay_corner_order(self):
        rng = np.random.default_rng(3491)
        angles = np.sort(rng.uniform(0, 2 * np.pi, (1024, 5)), axis=1)[:, ::-1]
        points = np.stack((np.cos(angles), 1.5 * np.sin(angles)), axis=2)
        cells = shapely.polygons(points)
        expected = triangulate_polygons(cells)
        with patch.object(shapely, "constrained_delaunay_triangles", wraps=shapely.constrained_delaunay_triangles) as cdt:
            triangles, owners = _cell_triangles(cells)
        self.assertLess(sum(len(call.args[0]) for call in cdt.call_args_list), 10)
        np.testing.assert_array_equal(triangles, expected[0])
        np.testing.assert_array_equal(owners, expected[1])
        corners = triangles.reshape(-1, 9, 2)
        indices = np.argmax((corners[:, :, None] == points[:, None]).all(axis=3), axis=2)
        self.assertEqual(len(np.unique(indices, axis=0)), 6)

    def test_ambiguous_pentagons_use_general_triangulation(self):
        angle = -np.arange(5) * (2 * np.pi / 5)
        cyclic = np.column_stack((np.cos(angle), np.sin(angle)))
        convex = cyclic * [1., 2.]
        concave = convex.copy()
        concave[0] = [0., 0.]
        flat = convex.copy()
        flat[0] = (flat[1] + flat[4]) / 2
        rings = np.stack((cyclic, convex[::-1], concave, flat, convex[[0, 2, 4, 1, 3]]))
        rows, _ = _simple_pentagons(rings)
        self.assertEqual(len(rows), 0)
        cells = list(shapely.polygons(rings[:-1])) + [shapely.Point(0, 0), shapely.Polygon(convex)]
        cells *= 64
        for actual, expected in zip(_cell_triangles(cells), triangulate_polygons(cells), strict=True):
            np.testing.assert_array_equal(actual, expected)

    def test_group_projection_matches_separate_meshes_including_empty_contacts(self):
        triangle = shapely.Polygon([(1e-8, 0), (0, 1), (1, 0)])
        line = shapely.LineString([(0, 0), (2, 0)])
        islands = shapely.MultiPolygon([shapely.box(0, 0, 1, 1), shapely.box(2, 2, 3, 3)])
        groups = [[triangle] * 127, [line], [islands, triangle], [line, line]]
        cells = [cell for group in groups for cell in group]
        ground = np.tile([[0., 0., 1., 0.], [8., 0., 5., 0.], [0., 8., 3., 0.]], (len(cells), 1, 1))
        ground[:, :, 3] = np.arange(len(cells))[:, None]
        meshes = project_groups(cells, ground, [len(g) for g in groups], corner_tolerance=1e-7)
        start = 0
        for group, (vertices, faces) in zip(groups, meshes, strict=True):
            end = start + len(group)
            expected = project_triangles(group, ground[start:end], corner_tolerance=1e-7)
            np.testing.assert_array_equal(vertices, expected[0])
            np.testing.assert_array_equal(faces, expected[1])
            start = end

    def test_nested_triangle_order_matches_individually_oriented_parts(self):
        # A contact contributes no triangles. The two islands share a parent
        # and the thin polygon must keep its orientation and first corner.
        islands = shapely.MultiPolygon(
            [shapely.box(0, 0, 1, 1), shapely.box(2, 2, 3, 3)]
        )
        thin = shapely.Polygon([(0, 0), (1, 1), (2, 2 + 1e-15)])
        cells = [islands, shapely.Point(0, 0), thin, shapely.reverse(thin)] * 32
        ground = np.tile([[0., 0., 0.], [8., 0., 0.], [0., 8., 0.]], (len(cells), 1, 1))
        ground[:, :, 2] = np.arange(len(cells))[:, None]
        triangles, owner = shapely.get_parts(
            shapely.constrained_delaunay_triangles(cells), return_index=True
        )
        expected = shapely.get_coordinates(shapely.orient_polygons(triangles))
        vertices, faces = project_triangles(cells, ground)
        np.testing.assert_array_equal(
            vertices[faces, :2], expected.reshape(-1, 4, 2)[:, :3]
        )
        np.testing.assert_array_equal(vertices[:, 2], np.repeat(owner, 3))

    def test_split_cells_and_holes_keep_their_parent_across_empty_contacts(self):
        # Coincident footprints on different storeys carry different attributes.
        xy = np.array([[0, 0], [10, 0], [0, 10]], dtype=float)
        x, y = xy.T
        base = np.c_[xy, 2 * x - y, x / 10, y / 10]
        top = base[::-1] + [0, 0, 12, 1, 2]
        islands = shapely.MultiPolygon(
            [shapely.box(0, 0, 1, 1), shapely.box(2, 2, 3, 3)]
        )
        line = shapely.LineString([(0, 4), (4, 4)])
        patch = shapely.box(0, 0, 4, 4).difference(shapely.box(1, 1, 2, 2))
        cells = [shapely.GeometryCollection([line, islands]), line, patch]
        vertices, faces = project_triangles(cells, np.stack([base, base, top]))
        triangles = vertices[faces]
        polygons = shapely.polygons(triangles[:, :, :2])
        self.assertTrue(shapely.is_ccw(shapely.get_exterior_ring(polygons)).all())
        for index, region in enumerate((islands, patch)):
            selected = triangles[:, 0, 3] >= 1 if index else triangles[:, 0, 3] < 1
            cover = polygons[selected]
            self.assertTrue(shapely.union_all(cover).equals(region))
            self.assertAlmostEqual(shapely.area(cover).sum(), region.area)
            x, y, z, u, v = triangles[selected].reshape(-1, 5).T
            np.testing.assert_allclose(z, 2 * x - y + index * 12)
            np.testing.assert_allclose(u, x / 10 + index)
            np.testing.assert_allclose(v, y / 10 + index * 2)

    def test_touching_only_has_no_draw_faces_but_keeps_the_vertex_layout(self):
        cells = [shapely.Point(0, 0), shapely.LineString([(0, 0), (1, 0)])]
        vertices, faces = project_triangles(cells, np.zeros((2, 3, 6)))
        self.assertEqual(vertices.shape, (0, 6))
        self.assertEqual(faces.shape, (0, 3))

    def test_large_mixed_batch_matches_constrained_triangulation_and_parent_order(self):
        # Both diagonals, ambiguous circles, reversed winding and non-polygon
        # contacts occur alongside cells with holes in the same batch.
        triangle = shapely.Polygon([(0, 0), (0, 2), (2, 0)])
        shapes = [
            triangle,
            shapely.Polygon([(0, 0), (0, 1), (2, 2), (2, 0)]),
            shapely.LineString([(0, 0), (0, 1), (2, 1), (2, 0)]),
            shapely.Polygon([(0, 0), (0, 2), (2, 1), (2, 0)]),
            shapely.Polygon([(0, 0), (0, 2), (2, 2 + 1e-12), (2, 0)]),
            shapely.Polygon([(0, 0), (0, 3), (1, .5), (3, 0)]),
            shapely.reverse(triangle),
            shapely.box(0, 0, 3, 3) - shapely.box(1, 1, 2, 2),
            shapely.GeometryCollection([triangle, shapely.Point(3, 3)]),
            shapely.box(0, 0, 2, 2),
        ]
        cells = shapes * 16
        # Each cell belongs to a different level even when projections coincide.
        ground = np.tile([[0., 0., 1., 0.], [8., 0., 5., 0.], [0., 8., 3., 0.]], (len(cells), 1, 1))
        ground[:, :, 3] = np.arange(len(cells))[:, None]
        expected = np.concatenate([
            project_triangles([cell], face[None])[0]
            for cell, face in zip(cells, ground, strict=True)
        ])
        vertices, faces = project_triangles(cells, ground)
        np.testing.assert_array_equal(vertices, expected)
        np.testing.assert_array_equal(faces.ravel(), np.arange(len(expected)))

    def test_large_simple_mesh_skips_general_triangulation(self):
        triangles = [shapely.Polygon([(0, 0), (0, 2), (2, 0)])] * 128
        quads = [shapely.Polygon([(0, 0), (0, 1), (2, 2), (2, 0)])] * 128
        ground = np.tile([[0., 0., 1.], [8., 0., 5.], [0., 8., 3.]], (128, 1, 1))
        with patch.object(shapely, "constrained_delaunay_triangles", wraps=shapely.constrained_delaunay_triangles) as cdt:
            for cells, count in ((triangles, 128), (quads, 256)):
                _, faces = project_triangles(cells, ground)
                self.assertEqual(len(faces), count)
            self.assertFalse(any(len(call.args[0]) for call in cdt.call_args_list))

    def test_projection_batches_keep_fields_and_unique_corner_matches(self):
        cell = shapely.Polygon([(1e-8, 0), (0, 0.5), (0.25, 0.25)])
        cells = [cell] * 8201
        ground = np.tile([[0., 0., 1., 0.], [1., 0., 3., 0.], [0., 1., 5., 0.]], (len(cells), 1, 1))
        ground[:, :, 3] = np.arange(len(cells))[:, None] + [0., 2., 1.]
        vertices, faces = project_triangles(cells, ground, corner_tolerance=1e-7)
        expected = np.tile([[0., 0., 1., 0.], [.25, .25, 2.5, .75], [0., .5, 3., .5]], (len(cells), 1, 1))
        expected[:, :, 3] += np.arange(len(cells))[:, None]
        np.testing.assert_array_equal(vertices[faces], expected)

    def test_snap_restores_all_fields_only_at_a_unique_parent_corner(self):
        source = np.array([[[0, 0, 7, 0], [1, 0, 8, 1], [0, 1, 9, 2]]], dtype=float)
        cell = shapely.Polygon([(1e-8, 0), (1, 0), (0, 0.5)])
        vertices, _ = project_triangles([cell], source, corner_tolerance=1e-7)
        np.testing.assert_array_equal(
            vertices[np.argmin(vertices[:, :2].sum(axis=1))], source[0, 0]
        )
        np.testing.assert_array_equal(vertices[vertices[:, 1].argmax()], [0, 0.5, 8, 1])

        # The midpoint is close to two corners of this short edge.
        source[0, 1, 0] = 1.5e-7
        clipped = shapely.Polygon([(7.5e-8, 0), (1.5e-7, 0), (0, 0.5)])
        vertices, _ = project_triangles([clipped], source, corner_tolerance=1e-7)
        midpoint = vertices[np.argmin(vertices[:, :2].sum(axis=1))]
        np.testing.assert_allclose(midpoint, [7.5e-8, 0, 7.5, 0.5])
