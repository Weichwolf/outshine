import unittest

import numpy as np
import shapely
from outshine.geometry.mesh_buffers import MeshBuffers, cap_coordinates
from outshine.geometry.normals import face_vectors, vertex_normals


class MeshBufferTests(unittest.TestCase):
    def test_face_vectors_keep_strided_bed_positions_and_partial_blocks(self):
        rng = np.random.default_rng(345)
        faces = rng.integers(0, 5000, (16385, 3), dtype=np.int32)
        for dtype in (np.float32, np.float64):
            bed = rng.normal(size=(5000, 4)).astype(dtype)
            original = bed.copy()
            vertices = bed[:, :3]
            a, b, c = vertices[faces].transpose(1, 0, 2)
            expected = np.cross(b - a, c - a)
            np.testing.assert_array_equal(face_vectors(vertices, faces), expected, strict=True)
            np.testing.assert_array_equal(bed, original, strict=True)

    def test_shared_normals_keep_component_sums_in_corner_order(self):
        rng = np.random.default_rng(249)
        faces = rng.integers(0, 50, (150, 3))
        used = np.arange(51) % 2 == 0
        for dtype in (np.float32, np.float64):
            vertices = rng.normal(size=(51, 3)).astype(dtype)
            a, b, c = vertices[faces].transpose(1, 0, 2)
            area = np.cross(b - a, c - a)
            expected = np.zeros_like(vertices)
            for corner in faces.T:
                np.add.at(expected, corner, area)
            expected /= np.maximum(1e-15, np.linalg.norm(expected, axis=1, keepdims=True))
            np.testing.assert_array_equal(vertex_normals(vertices, faces), expected, strict=True)
            np.testing.assert_array_equal(
                vertex_normals(vertices, faces, used=used), expected[used], strict=True,
            )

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
