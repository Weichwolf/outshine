import unittest

import numpy as np
import shapely
from outshine.geometry.mesh_buffers import MeshBuffers, cap_coordinates


class MeshBufferTests(unittest.TestCase):
    def test_cap_keeps_triangle_order_across_sections_and_holes(self):
        empty = shapely.Polygon()
        self.assertEqual(cap_coordinates(empty).shape, (0, 2))
        pieces = [
            shapely.box(0, 0, 4, 5).difference(shapely.box(1, 1, 2, 3)),
            empty, shapely.box(4, 0, 6, 5),
        ]
        triangles = shapely.get_parts(shapely.constrained_delaunay_triangles(pieces))
        expected = [t.exterior.coords[:3] for t in shapely.orient_polygons(triangles)]
        np.testing.assert_array_equal(cap_coordinates(pieces), np.reshape(expected, (-1, 2)))

    def test_packing_preserves_indices_and_late_appends(self):
        vertices = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0]])
        faces = np.array([[0, 1, 2]])
        plain, packed = MeshBuffers(), MeshBuffers()
        for meshes in (plain, packed):
            meshes.add("deck", vertices, faces)
            meshes.add("empty", [], [])
        packed.pack()
        earlier_vertices, earlier_faces = packed["deck"]
        for meshes in (plain, packed):
            meshes.add("deck", vertices + [0, 0, 1], faces)
            meshes.add("empty", vertices, faces)
            meshes.add("deck", [], [])
        for material in plain:
            for actual, expected in zip(packed[material], plain[material], strict=True):
                self.assertIsInstance(actual, np.ndarray)
                np.testing.assert_array_equal(actual, expected)
        np.testing.assert_array_equal(earlier_vertices, vertices)
        np.testing.assert_array_equal(earlier_faces, faces)
