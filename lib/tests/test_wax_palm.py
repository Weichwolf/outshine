import unittest

import numpy as np
from outshine.vegetation.plants.ceroxylon.quindiuense import (
    HEIGHTS,
    PINNAE,
    RACHIS,
    SCARS,
    STIPE,
    wax_palm,
)


class WaxPalmTest(unittest.TestCase):
    def test_detail_levels_share_adult_stipe_and_crown_envelopes(self):
        for variant, height in enumerate(HEIGHTS):
            far, far_radius = wax_palm(variant, False)
            near, near_radius = wax_palm(variant, True)
            self.assertEqual(set(near), {STIPE, SCARS, RACHIS, PINNAE})
            self.assertAlmostEqual(near_radius, far_radius, delta=0.08)
            self.assertLess(len(far[PINNAE][1]), len(near[PINNAE][1]) / 3)
            for product in (far, near):
                for vertices, faces in product.values():
                    self.assertTrue(np.isfinite(vertices).all())
                    triangles = vertices[faces]
                    area = np.linalg.norm(
                        np.cross(
                            triangles[:, 1] - triangles[:, 0],
                            triangles[:, 2] - triangles[:, 0],
                        ),
                        axis=1,
                    )
                    self.assertTrue((area > 0).all())
                self.assertAlmostEqual(product[STIPE][0][:, 2].min(), -0.07, places=5)
                self.assertAlmostEqual(
                    product[STIPE][0][:, 2].max(), height - 0.07, places=5
                )
                self.assertGreater(product[PINNAE][0][:, 2].max(), height + 0.6)
            np.testing.assert_array_equal(far[RACHIS][0][0], near[RACHIS][0][0])


if __name__ == "__main__":
    unittest.main()
