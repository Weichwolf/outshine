import unittest
from types import SimpleNamespace

import numpy as np
from outshine.vegetation.pacific_ferns import fern_mask
from outshine.vegetation.plants.polystichum import munitum
from outshine.vegetation.species_catalog import load_species_catalog


class PacificFernTest(unittest.TestCase):
    def test_woodland_and_native_range_gate_the_regional_recipe(self):
        xy = np.zeros((4, 2))
        cover = SimpleNamespace(
            atlas=SimpleNamespace(
                species=load_species_catalog(),
                native_mask=lambda lat, lon, taxon: np.array([True, False, True, True]),
            ),
            coordinates=lambda cells: cells.T,
            land_cells=lambda cells, include_wood: (
                np.array([10, 10, 60, 10]),
                np.array([351, 351, 359, 377]),
            ),
        )
        np.testing.assert_array_equal(
            fern_mask(cover, xy, redwood=None), [True, False, False, False]
        )
        # Archives inferred sword fern from the surveyed redwood community.
        cover.atlas.species = SimpleNamespace(records={})
        np.testing.assert_array_equal(
            fern_mask(
                cover, xy, redwood=lambda cells: np.array([True, False, False, False])
            ),
            [True, False, False, False],
        )

    def test_needle_toothed_pinna_retains_its_basal_auricle(self):
        vertices, _ = munitum.pinna(True)
        rows = vertices.reshape(-1, 3, 3)
        self.assertGreater(rows[2, 2, 0], -1.8 * rows[2, 0, 0])
        self.assertLess(rows[-2, 2, 0], rows[2, 2, 0] * 0.3)

    def test_detail_levels_keep_the_rosette_envelope(self):
        for variant in range(4):
            with self.subTest(variant=variant):
                coarse, low_radius = munitum.geometry(variant, False)
                fine, high_radius = munitum.geometry(variant, True)
                c, low_faces = coarse[munitum.FROND]
                f, high_faces = fine[munitum.FROND]
                self.assertTrue(np.isfinite(c).all() and np.isfinite(f).all())
                self.assertLess(high_radius, 1.3)
                self.assertAlmostEqual(low_radius, high_radius, delta=0.035)
                self.assertAlmostEqual(c[:, 2].max(), f[:, 2].max(), delta=0.035)
                self.assertGreater(f[:, 2].max(), 0.5)
                self.assertGreater(len(high_faces), 15 * len(low_faces))
