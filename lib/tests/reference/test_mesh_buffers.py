import unittest

import numpy as np
from outshine.geometry.mesh_buffers import MeshBuffers


class MeshBufferTests(unittest.TestCase):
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
