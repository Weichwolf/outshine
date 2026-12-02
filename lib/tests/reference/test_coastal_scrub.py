import unittest

import numpy as np
import shapely
from outshine.vegetation.coastal_scrub import SCRUB_BATCH, ScrubSites, scrub_geometry


class CoastalScrubTest(unittest.TestCase):
    def test_fitted_support_and_exclusive_tile_ownership(self):
        xy = np.array(((-1, 1), (0, 1), (1, 1), (3, 1)))
        marks = np.repeat([[0.2, 0.3, 0.5]], len(xy), axis=0)
        footprint = shapely.box(-2, 0, 4, 2)
        sites = ScrubSites(xy, marks, np.ones(len(xy)), footprint)
        triangles = np.array(((0, 1, 2), (0, 2, 3)))
        sloped = np.array(((-2, 0, 2), (2, 0, 6), (2, 2, 6), (-2, 2, 2)))
        road = np.array(((2, 0, 6), (4, 0, 8), (4, 2, 8), (2, 2, 6)))
        supports = [("ground", sloped, triangles), ("road", road, triangles)]
        left = tuple(sites.rooted(supports, (-2, 0, 0, 2), np.zeros(2)))
        right = tuple(sites.rooted(supports, (0, 0, 4, 2), np.zeros(2)))
        self.assertEqual(left[0][0][0], SCRUB_BATCH)
        self.assertEqual(right[0][0], left[0][0])
        roots = np.concatenate((left[0][1], right[0][1]))
        np.testing.assert_array_equal(roots[:, :2], xy[:3])
        np.testing.assert_allclose(roots[:, 2], (2.945, 3.945, 4.945), atol=1e-6)

    def test_morphology_stays_low_at_each_detail_level(self):
        for variant in range(4):
            meshes = [
                scrub_geometry(group)
                for group in (variant, variant + 4, variant + 8)
            ]
            tops = [max(v[:, 2].max() for v, _ in parts.values()) for parts in meshes]
            radius = max(
                np.linalg.norm(vertices[:, :2], axis=1).max()
                for parts in meshes for vertices, _ in parts.values()
            )
            self.assertLess(max(tops) - min(tops), 0.11)
            self.assertLess(1.39 * max(tops), 1.56)
            self.assertLess(1.39 * radius, 2.0)
