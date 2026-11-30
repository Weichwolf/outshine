import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.vegetation.plants.yucca.elata import (
    SOAP_BARK,
    SOAP_LEAVES,
    SOAP_STALK,
    soaptree_yucca,
)
from outshine.vegetation.white_sands import GYPSUM_WOODY, survey_candidates


class WhiteSandsVegetationTests(unittest.TestCase):
    def test_rosettes_keep_the_same_stem_when_detail_changes(self):
        juvenile, _ = soaptree_yucca(0, True)
        young_height = juvenile[SOAP_LEAVES][0][:, 2].max()
        for variant in range(4):
            with self.subTest(variant=variant):
                coarse, _ = soaptree_yucca(variant, False)
                fine, _ = soaptree_yucca(variant, True)
                np.testing.assert_array_equal(coarse[SOAP_BARK][0], fine[SOAP_BARK][0])
                self.assertLess(fine[SOAP_BARK][0][:, 2].min(), 0)
                self.assertGreater(
                    len(fine[SOAP_LEAVES][1]), len(coarse[SOAP_LEAVES][1])
                )
        mature, _ = soaptree_yucca(3, True)
        self.assertGreater(mature[SOAP_LEAVES][0][:, 2].max(), young_height + 1)
        self.assertGreater(
            mature[SOAP_STALK][0][:, 2].max(), mature[SOAP_LEAVES][0][:, 2].max()
        )

    def test_observed_dune_candidates_filter_bare_units_and_introduced_taxa(self):
        plant = GYPSUM_WOODY[0]
        points = np.array(((1.0, 0), (3.0, 0), (7.0, 0), (12.0, 0)))
        marks = np.zeros((4, 3))
        atlas = SimpleNamespace(
            observed_cells=lambda *_: (np.array([1, 2, 1, 1]), None),
            observation_mask=lambda indices, units: (
                (indices == 1) & ("WHSA-VMI:1A" in units)
            ),
            native_mask=lambda *_: np.array([True, True, False, True]),
        )
        cover = SimpleNamespace(
            atlas=atlas,
            coordinates=lambda xy: xy.T,
            land_cells=lambda xy: (np.array([60, 60, 60, 0]), None),
            source=SimpleNamespace(
                lon=-106,
                lat=32,
                metres=np.array([94000, 111000]),
                height=lambda xy: 0.16 * xy[:, 0],
            ),
        )
        with patch(
            "outshine.vegetation.white_sands.tile_sites",
            return_value=((points, marks),),
        ):
            accepted, _ = survey_candidates(cover, plant, np.zeros(2), 18, 0)
        np.testing.assert_array_equal(accepted, points[:1])
