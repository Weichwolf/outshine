"""A split surface must retain the affine fields of its own parent face."""

import unittest

import numpy as np
import shapely
from outshine.geometry.triangle_projection import project_triangles


class TriangleProjection(unittest.TestCase):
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
