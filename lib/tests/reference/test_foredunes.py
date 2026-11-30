import unittest
from types import SimpleNamespace

import numpy as np
from outshine.vegetation.foredunes import PINGAO, SPINIFEX, foredune_habitat
from outshine.vegetation.plants.ficinia import spiralis
from outshine.vegetation.plants.spinifex import sericeus
from shapely.geometry import Point, box


class ForeduneTests(unittest.TestCase):
    def test_leaves_and_fruit_keep_the_distinct_silhouettes(self):
        summer, radius = sericeus.spinifex(0, True, fruit=True)
        winter, _ = sericeus.spinifex(0, True)
        coarse, coarse_radius = sericeus.spinifex(0, False)
        np.testing.assert_array_equal(
            winter[sericeus.STOLONS][0], coarse[sericeus.STOLONS][0]
        )
        self.assertAlmostEqual(coarse_radius, radius, delta=0.02)
        self.assertIn(sericeus.HEADS, summer)
        self.assertNotIn(sericeus.HEADS, winter)
        spinifex_height = np.asarray(summer[sericeus.LEAVES][0])[:, 2].max()
        sedge, _ = spiralis.pingao(0, True)
        self.assertLess(spinifex_height, 0.34)
        self.assertIn(spiralis.FRESH, sedge)
        self.assertIn(spiralis.DRY, sedge)
        self.assertGreater(
            np.asarray(sedge[spiralis.FRESH][0])[:, 2].max(), spinifex_height + 0.18
        )

    def test_foredune_habitat_keeps_open_beach_and_wet_ground_free(self):
        sand = box(-40, 0, 0, 40)
        cover = SimpleNamespace(
            atlas=SimpleNamespace(
                species=SimpleNamespace(records={SPINIFEX.taxon, PINGAO.taxon})
            ),
            overrides=(
                ("scrub", box(0, 0, 40, 40)),
                ("wood", box(2, 28, 18, 40)),
            ),
        )
        water = (SimpleNamespace(footprint=box(-60, -10, 50, 2)),)
        habitat = foredune_habitat(cover, sand, water)
        self.assertTrue(habitat.contains(Point(-2, 10)))
        self.assertTrue(habitat.contains(Point(10, 10)))
        for point in ((-10, 10), (-2, 5), (12, 35), (22, 10)):
            self.assertFalse(habitat.contains(Point(point)))
