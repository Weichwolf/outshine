"""Physical scale and contact of an individually recorded Fitzroya."""

import unittest

import numpy as np
import shapely
from outshine.vegetation.atlas import grid_cell
from outshine.vegetation.plants.fitzroya import cupressoides

from lib.tests.fixtures.vegetation.build_atlas import alerce_recorded_tree


class FitzroyaTest(unittest.TestCase):
    def test_bark_ridges_retain_geometric_relief_in_the_coarse_bole(self):
        heights = np.linspace(1.6, 6.0, 45)[:, None]
        taper = np.ones(len(heights))
        spans = []
        for detailed, count in ((True, 224), (False, 64)):
            angles = np.linspace(-np.pi, np.pi, count, endpoint=False)
            relief = cupressoides.bark_relief(
                angles, heights, 2.35, taper, detailed, 1044
            )
            low, high = np.percentile(relief, [5, 95])
            spans.append(high - low)
            np.testing.assert_allclose(
                relief,
                cupressoides.bark_relief(
                    angles + 2 * np.pi, heights, 2.35, taper, detailed, 1044
                ),
            )
            self.assertGreater(np.std(np.diff(relief, axis=0)), 0.001)
        self.assertGreater(spans[0], spans[1])
        self.assertGreater(spans[1], 0.025)

    def test_measured_bole_scale_and_slope_contact_at_both_levels(self):
        def grade(xy):
            return xy @ [0.44, 0.51]

        for detailed in (False, True):
            with self.subTest(detailed=detailed):
                stem = cupressoides.bole(30, 4.7, 3.88, grade, detailed)
                foot = stem["rings"][0]
                self.assertLess(np.max(foot[:, 2] - grade(foot[:, :2])), -0.08)
                breast = next(
                    ring for ring in stem["rings"] if np.allclose(ring[:, 2], 1.3)
                )
                area = shapely.Polygon(breast[:, :2]).area
                self.assertAlmostEqual(2 * np.sqrt(area / np.pi), 4.7)
                self.assertAlmostEqual(stem["vertices"][:, 2].max(), 30)
                self.assertGreater(np.linalg.norm(foot[:, :2], axis=1).max(), 3.3)
                self.assertLessEqual(np.linalg.norm(foot[:, :2], axis=1).max(), 3.88 + 1e-12)

    def test_record_is_selected_only_in_its_atlas_tile(self):
        tile, _ = grid_cell(-40.1951633, -73.4511986)
        [records] = alerce_recorded_tree([tile]).values()
        [record] = records
        self.assertEqual(record["taxon"], cupressoides.TAXON_ID)
        self.assertIsNone(record["canopy_ns_m"])
        self.assertEqual((record["height_m"], record["dbh_m"]), (30.0, 4.7))
        self.assertEqual(alerce_recorded_tree([(tile[0] + 1, tile[1])]), {})

    def test_large_bole_defers_when_the_footprint_is_reserved(self):
        grade = lambda xy: np.zeros(len(xy))
        self.assertIsNone(
            cupressoides.rooted_geometry(30, 4.7, None, grade, 2.8, 8, 1044)
        )
