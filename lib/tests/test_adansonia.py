"""Survey scale, dry-season silhouette and solved contact of African baobabs."""

import unittest
from zlib import crc32

import numpy as np
from outshine.materials.ground_detail import ground_detail
from outshine.sources.habitat_grid import grid_cell
from outshine.vegetation.atlas import RecordedTree
from outshine.vegetation.plants.adansonia import digitata

from lib.tests.fixtures.vegetation.build_atlas import (
    KUBU_TREE_SOURCE,
    kubu_recorded_trees,
)


class AdansoniaTest(unittest.TestCase):
    def test_bark_detail_bakes_in_the_shared_renderer_registry(self):
        detail = ground_detail(digitata.BARK)
        self.assertTrue(np.isfinite(detail).all())
        self.assertGreater(np.ptp(detail[:, :, 0]), 0.1)

    def test_survey_uses_one_stem_per_distinguishable_location_and_preserves_girth(self):
        key, _ = grid_cell(-20.893060, 25.827032)
        [raw] = kubu_recorded_trees([key]).values()
        records = [RecordedTree(**row) for row in raw]
        self.assertEqual(len(records), 8)
        self.assertEqual(len({(tree.latitude, tree.longitude) for tree in records}), 8)
        self.assertEqual({tree.taxon for tree in records}, {digitata.TAXON_ID})
        tree = next(tree for tree in records if tree.asset_id == "Bao1-2")
        self.assertEqual((tree.height_m, tree.girth_m, tree.dbh_m), (12.5, 6.0, None))
        self.assertEqual(kubu_recorded_trees([(key[0] + 1, key[1])]), {})

    def test_bole_keeps_the_measured_perimeter_and_meets_the_slope(self):
        def grade(xy):
            return xy @ [0.18, -0.12]

        for detailed in (False, True):
            shape, z, _ = digitata.bole(6.0, 6.2, grade, np.random.default_rng(1), detailed)
            rings = shape["rings"]
            foot = rings[0]
            self.assertTrue(np.allclose(foot[:, 2], grade(foot[:, :2]) - 0.06))
            reference = rings[np.searchsorted(z, 1.3)]
            lengths = np.linalg.norm(np.roll(reference, 1, axis=0) - reference, axis=1)
            self.assertAlmostEqual(lengths.sum(), 6.0)
            self.assertGreater(np.ptp(np.linalg.norm(foot[:, :2], axis=1)), 0.19)

    def test_recorded_crowns_keep_wood_when_dry_and_add_compound_leaves_when_green(self):
        key, _ = grid_cell(-20.893060, 25.827032)
        [rows] = kubu_recorded_trees([key]).values()
        for tree in rows:
            seed = crc32(f"{KUBU_TREE_SOURCE}:{tree['asset_id']}".encode())
            with self.subTest(tree=tree["asset_id"]):
                args = (tree["height_m"], tree["girth_m"], lambda xy: 0.12 * xy[:, 0], 8, 25, seed)
                winter = digitata.rooted_geometry(*args, foliage=digitata.leaf_fraction(5, -20.9))
                summer = digitata.rooted_geometry(*args, foliage=digitata.leaf_fraction(1, -20.9))
                self.assertEqual(set(winter), {digitata.BARK})
                self.assertIn(digitata.LEAFLETS, summer)
                np.testing.assert_array_equal(winter[digitata.BARK][0], summer[digitata.BARK][0])
                bark = np.asarray(winter[digitata.BARK][0])
                self.assertGreater(bark[:, 2].max(), 0.86 * tree["height_m"])
                self.assertLess(bark[:, 2].max(), tree["height_m"] + 0.35)
                self.assertGreater(np.ptp(bark[:, 0]), tree["girth_m"] / np.pi)
        self.assertIsNone(digitata.rooted_geometry(12.5, 6, lambda xy: 0 * xy[:, 0], 0.9, 25, 1))
