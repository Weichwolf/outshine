from unittest import TestCase

import numpy as np
from outshine.materials.palette import WATER_IOR
from outshine.rendering.water_transmission import (
    _clip_submerged,
    aperture_faces,
    flat_aperture,
    subdivide,
    vertex_normals,
)


class WaterTransmissionTest(TestCase):
    def test_surface_plane_keeps_the_wet_fraction_of_both_shore_faces(self):
        pavement = np.array([[0, 0, -0.5], [1, 0, 0.5], [1, 1, 0.5], [0, 1, -0.5]])
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        points, faces = _clip_submerged(pavement, faces, np.zeros(4))
        triangles = points[faces]
        self.assertTrue((triangles[:, :, 2] <= 0).all())
        self.assertEqual(triangles[:, :, 0].max(), 0.5)
        a, b, c = triangles.transpose(1, 0, 2)
        area = np.cross(b - a, c - a)[:, 2] / 2
        self.assertTrue((area > 0).all())
        self.assertAlmostEqual(area.sum(), 0.5)

    def test_aperture_keeps_a_crossing_face_and_uses_neighbouring_normals(self):
        triangles = np.array([[0, 1, 2], [1, 3, 4], [3, 4, 5]])
        x = np.array([-2.0, 2.0, 0.0, 2.1, 2.3, 2.5])
        y = np.array([0.0, 0.0, 0.5, 0.2, -0.2, 0.3])
        forward = np.ones(len(x))
        faces = aperture_faces(triangles, x, y, forward, np.ones(len(x), dtype=bool))
        np.testing.assert_array_equal(faces, triangles[:1])
        vertices = np.column_stack((x, y, [0.0, 0.0, 0.1, 0.3, -0.4, 0.0]))
        used = np.zeros(len(vertices), dtype=bool)
        used[faces] = True
        np.testing.assert_array_equal(
            vertex_normals(vertices, triangles, used=used),
            vertex_normals(vertices, triangles)[used],
        )

    def test_aperture_obeys_snell_at_nadir_and_grazing_angles(self):
        level = 3.21
        eye = np.array([5.2, -8.7, level + 0.16])
        points = np.array(
            [
                [5.2, -8.7, level - 1.8],
                [5.7, -8.6, level - 0.3],
                [-4.8, 2.2, level - 2.7],
                [42.0, -67.0, level - 6.9],
                [15.0, -24.0, level],
            ]
        )
        entry, length = flat_aperture(eye, level, points)
        incoming = entry - eye
        incoming /= np.linalg.norm(incoming, axis=1, keepdims=True)
        refracted = incoming[:, :2] / WATER_IOR
        direction = np.column_stack(
            (refracted, -np.sqrt(1 - np.sum(refracted**2, axis=1)))
        )
        self.assertTrue((entry[:, 2] == level).all())
        np.testing.assert_allclose(
            entry + length[:, None] * direction, points, atol=2e-5, rtol=0
        )

    def test_subdivision_tiles_the_same_bed_plane_with_consistent_winding(self):
        original = np.array([[[0.0, 0.0, -0.5], [4.0, 0.0, -1.0], [1.0, 3.0, -1.3]]])
        patches = subdivide(subdivide(original))
        a, b, c = patches.transpose(1, 0, 2)
        normal = np.cross(
            original[0, 1] - original[0, 0], original[0, 2] - original[0, 0]
        )
        normals = np.cross(b - a, c - a)
        self.assertEqual(len(patches), 16)
        np.testing.assert_allclose(normals, np.broadcast_to(normal / 16, normals.shape))
        np.testing.assert_allclose((patches - original[0, 0]) @ normal, 0, atol=1e-14)
