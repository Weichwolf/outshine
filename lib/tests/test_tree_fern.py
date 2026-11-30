import unittest

import numpy as np
from outshine.vegetation.plants.alsophila.manniana import (
    CAUDEX,
    PINNULES,
    RACHIS,
    spiny_tree_fern,
)


class TreeFernTests(unittest.TestCase):
    def test_lods_share_crown_extent_and_projected_leaf_area(self):
        heights = []
        for variant in range(4):
            with self.subTest(variant=variant):
                (medium, medium_radius), (fine, fine_radius) = (
                    spiny_tree_fern(variant, detailed) for detailed in (False, True)
                )
                self.assertEqual(set(fine), {CAUDEX, RACHIS, PINNULES})
                self.assertAlmostEqual(fine_radius, medium_radius, delta=0.08)
                self.assertGreater(fine_radius, 2)
                self.assertLess(fine_radius, 3.3)
                stem = fine[CAUDEX][0]
                self.assertAlmostEqual(stem[:, 2].min(), 0, delta=0.02)
                heights.append(stem[:, 2].max())
                self.assertAlmostEqual(
                    heights[-1], medium[CAUDEX][0][:, 2].max(), delta=0.03
                )
                self.assertLess(len(medium[PINNULES][1]), len(fine[PINNULES][1]) / 8)
                area = []
                for products in (medium, fine):
                    points, faces = products[PINNULES]
                    a, b, c = points[faces].transpose(1, 0, 2)
                    area.append(0.5 * np.abs(np.cross(b - a, c - a)[:, 2]).sum())
                self.assertAlmostEqual(area[0] / area[1], 1, delta=0.17)
        self.assertGreater(np.ptp(heights), 2.0)
