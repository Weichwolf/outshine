"""Physical scale and contact of an individually recorded Fitzroya."""

import unittest

import numpy as np
import shapely
from outshine.sources.habitat_grid import grid_cell
from outshine.vegetation.bole_epiphytes import hanging_frond
from outshine.vegetation.plants.fitzroya import cupressoides
from outshine.vegetation.plants.hymenophyllum import umbratile
from outshine.vegetation.trunk_climbers import bole_contact

from lib.tests.fixtures.vegetation.build_atlas import alerce_recorded_tree


class FitzroyaTest(unittest.TestCase):
    def test_filmy_fern_starts_on_the_bark_and_hangs_outward(self):
        grade = lambda xy: xy @ [0.18, 0.23]
        host = cupressoides.bole(30, 4.7, 3.88, grade, True)
        rings = host["rings"]
        heights = rings[..., 2].mean(axis=1)
        root, bearing = 1.9, 1.2
        level = np.interp([root], heights, np.arange(len(heights)))
        anchor, radial = bole_contact(rings, level, np.array([bearing]))
        for variant in range(umbratile.VARIANTS):
            with self.subTest(variant=variant):
                shape, _ = umbratile.frond(variant)
                self.assertTrue(0.055 <= shape[:, 1].max() <= 0.115)
                self.assertLessEqual(np.ptp(shape[:, 0]), 0.025)
                points = hanging_frond(rings, heights, root, bearing, 2.35, shape, 0)
                petiole = np.flatnonzero(
                    np.isclose(shape[:, 1], 0, atol=1e-12) & (shape[:, 0] == 0)
                )
                np.testing.assert_allclose(points[petiole], anchor)
                tip = points[shape[:, 1].argmax()]
                self.assertLess(tip[2], anchor[0, 2] - 0.045)
                self.assertGreater((tip - anchor[0]) @ radial[0], 0.009)

    def test_recorded_host_requires_fern_habitat(self):
        grade = lambda xy: xy @ [0.18, 0.23]
        args = (30, 4.7, None, grade, 3.88, 6.8, 1044)
        self.assertNotIn(umbratile.LAMINA, cupressoides.rooted_geometry(*args))
        geometry = cupressoides.rooted_geometry(*args, epiphyte_grade=grade)
        points, faces = geometry[umbratile.LAMINA]
        self.assertGreater(len(faces), 0)
        points = np.asarray(points)
        self.assertTrue(np.all(points[:, 2] > grade(points[:, :2]) + 0.10))

    def test_fern_sites_stay_on_the_bole_when_the_collar_grade_changes(self):
        slope = np.array([0.18, 0.23])

        def anchor_grade(xy):
            return xy @ slope

        cases = []
        for shift in (0, 0.023):

            def grade(xy, shift=shift):
                return anchor_grade(xy) + shift

            geometry = cupressoides.rooted_geometry(
                30, 4.7, None, grade, 3.88, 6.8, 1044, epiphyte_grade=anchor_grade
            )
            cases.append(geometry[umbratile.LAMINA])
        np.testing.assert_allclose(cases[0][0], cases[1][0], atol=1e-12, rtol=0)
        np.testing.assert_array_equal(cases[0][1], cases[1][1])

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
                self.assertLessEqual(
                    np.linalg.norm(foot[:, :2], axis=1).max(), 3.88 + 1e-12
                )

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
