from unittest import TestCase

import numpy as np
from outshine.materials.palette import WATER_IOR
from outshine.rendering.water_transmission import flat_aperture, subdivide


class WaterTransmissionTest(TestCase):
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
